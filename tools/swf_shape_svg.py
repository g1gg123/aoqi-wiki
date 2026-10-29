"""把 SWF 里的图片（位图标签）与矢量形状导出成网页能用的 PNG/JPG/SVG（纯标准库）。

**两条路，优先位图**：
1. `DefineBitsJPEG2/3/4`、`DefineBitsLossless/Lossless2`——直接解出 PNG/JPG。实测 289 个
   已缓存 `peticon` SWF 里 **254 个带位图**，这是精灵头像的主力来源（`export_best_bitmap`）。
2. `DefineShape/2/3/4`——保守导出 SVG（`export_swf_to_svg`）：纯色填充与纯色描边可落地；
   渐变、位图填充、颜色变换相加项、多帧动画、接不成闭合环的边、几何自校验不符一律记
   警告并跳过，宁可缺图也不画错。该解码器目前只在合成样本上通过；真实 peticon 的 SHAPE
   记录位流尚未对上，属于已知限制（见 docs/research/2026-10-28-官方前端静态资源导出.md）。

用途：官方精灵头像（`peticon/peticon<faceId>~<版本>.swf`）体内没有位图，只有
`DefineShape*` + `DefineSprite` 矢量数据，网页不能当图片用。本模块按「只画得准的」
原则导出：纯色填充与纯色描边可以落地；**渐变、位图填充、颜色变换相加项、多帧动画、
无法闭合成环的边**一律记警告并跳过，宁可缺图也不画错。

规格参考：SWF File Format Specification v19（SHAPE/MATRIX/RECT 记录）。
单位换算：SWF 内部是 twips（1/20 像素），导出时统一除以 20 得到 SVG 用户单位（px）。
"""

import struct
import zlib

PX = 20.0  # 1 像素 = 20 twips

# 有意义的标签码
TAG_END = 0
TAG_SHOW_FRAME = 1
TAG_DEFINE_SHAPE = 2
TAG_PLACE_OBJECT2 = 26
TAG_REMOVE_OBJECT2 = 28
TAG_DEFINE_SHAPE2 = 22
TAG_DEFINE_SHAPE3 = 32
TAG_DEFINE_SHAPE4 = 83
TAG_DEFINE_SPRITE = 39
TAG_SYMBOL_CLASS = 76
TAG_PLACE_OBJECT3 = 70

# 位图标签（精灵头像的主力来源）
TAG_DEFINE_BITS_LOSSLESS = 20
TAG_DEFINE_BITS_JPEG2 = 21
TAG_DEFINE_BITS_JPEG3 = 35
TAG_DEFINE_BITS_LOSSLESS2 = 36
TAG_DEFINE_BITS_JPEG4 = 90

BITMAP_TAGS = (TAG_DEFINE_BITS_LOSSLESS, TAG_DEFINE_BITS_LOSSLESS2,
               TAG_DEFINE_BITS_JPEG2, TAG_DEFINE_BITS_JPEG3, TAG_DEFINE_BITS_JPEG4)

SHAPE_TAGS = (TAG_DEFINE_SHAPE, TAG_DEFINE_SHAPE2, TAG_DEFINE_SHAPE3, TAG_DEFINE_SHAPE4)


class ShapeError(Exception):
    """解析或导出失败；消息一律中文。"""


class UnsupportedShape(Exception):
    """遇到已知不支持的结构（渐变/位图填充/颜色变换等）；调用方记警告并跳过。"""


# ---------------------------------------------------------------- 基础读取


class BitReader(object):
    """SWF 的位级读取器（RECT/MATRIX/SHAPE 记录都是位打包的）。"""

    def __init__(self, data, pos=0):
        self.data = data
        self.pos = pos
        self.bit = 0

    def read_ub(self, n):
        """读 n 位无符号数；SWF 内位序为「高位在前」。"""
        if n == 0:
            return 0
        value = 0
        for _ in range(n):
            if self.pos >= len(self.data):
                raise ShapeError("位读取越界：偏移 %d 超出 %d 字节" % (self.pos, len(self.data)))
            byte = self.data[self.pos]
            value = (value << 1) | ((byte >> (7 - self.bit)) & 1)
            self.bit += 1
            if self.bit == 8:
                self.bit = 0
                self.pos += 1
        return value

    def read_sb(self, n):
        """读 n 位有符号数（补码）。"""
        if n == 0:
            return 0
        value = self.read_ub(n)
        if value & (1 << (n - 1)):
            value -= 1 << n
        return value

    def align(self):
        if self.bit:
            self.bit = 0
            self.pos += 1

    def read_u8(self):
        self.align()
        if self.pos >= len(self.data):
            raise ShapeError("字节读取越界：偏移 %d" % self.pos)
        value = self.data[self.pos]
        self.pos += 1
        return value

    def read_u16(self):
        self.align()
        if self.pos + 2 > len(self.data):
            raise ShapeError("读取 u16 越界：偏移 %d" % self.pos)
        value = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return value

    def read_u32(self):
        self.align()
        if self.pos + 4 > len(self.data):
            raise ShapeError("读取 u32 越界：偏移 %d" % self.pos)
        value = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return value

    def read_nbits(self):
        return self.read_ub(5)


def read_rect(reader):
    """RECT → (xmin, xmax, ymin, ymax)，单位 twips。"""
    nbits = reader.read_nbits()
    values = [reader.read_sb(nbits) for _ in range(4)]
    reader.align()
    return tuple(values)


def read_matrix(reader):
    """MATRIX → (scale_x, scale_y, skew0, skew1, tx, ty)；旋转/缩放部分做仿射合成。"""
    has_scale = reader.read_ub(1)
    if has_scale:
        nbits = reader.read_nbits()
        scale_x = reader.read_sb(nbits) / 65536.0
        scale_y = reader.read_sb(nbits) / 65536.0
    else:
        scale_x = scale_y = 1.0
    has_rotate = reader.read_ub(1)
    if has_rotate:
        nbits = reader.read_nbits()
        skew0 = reader.read_sb(nbits) / 65536.0
        skew1 = reader.read_sb(nbits) / 65536.0
    else:
        skew0 = skew1 = 0.0
    nbits = reader.read_nbits()
    tx = reader.read_sb(nbits)
    ty = reader.read_sb(nbits)
    reader.align()
    return (scale_x, skew0, skew1, scale_y, float(tx), float(ty))


IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(a, b):
    """仿射矩阵相乘：先 a 后 b 的复合（SVG 语义：点 → a → b 用 mat_mul(a,b)）。"""
    ax, ab, ac, ad, atx, aty = a
    bx, bb, bc, bd, btx, bty = b
    return (ax * bx + ab * bc, ax * bb + ab * bd,
            ac * bx + ad * bc, ac * bb + ad * bd,
            atx * bx + aty * bc + btx, atx * bb + aty * bd + bty)


def mat_apply(mat, x, y):
    a, b, c, d, tx, ty = mat
    return (a * x + c * y + tx, b * x + d * y + ty)


# ---------------------------------------------------------------- 形状解析


class Fill(object):
    def __init__(self, index, rgba):
        self.index = index
        self.rgba = rgba  # (r, g, b, a)，0-255


class Line(object):
    def __init__(self, index, rgba, width):
        self.index = index
        self.rgba = rgba
        self.width = width  # twips


class Edge(object):
    def __init__(self, start, end, control, fill0, fill1, line):
        self.start = start
        self.end = end
        self.control = control  # 曲边的二次贝塞尔控制点；直边为 None
        self.fill0 = fill0
        self.fill1 = fill1
        self.line = line


class Shape(object):
    def __init__(self):
        self.bounds = None  # (xmin, xmax, ymin, ymax) twips
        self.fills = []
        self.lines = []
        self.edges = []


def _read_rgba(reader, has_alpha):
    r = reader.read_u8()
    g = reader.read_u8()
    b = reader.read_u8()
    a = reader.read_u8() if has_alpha else 255
    return (r, g, b, a)


def _read_fill_styles(reader, has_alpha):
    count = reader.read_u8()
    if count == 0xFF:
        count = reader.read_u16()
    fills = []
    for index in range(count):
        kind = reader.read_u8()
        if kind != 0x00:
            # 0x10/0x12/0x13 渐变、0x40~0x43 位图填充：一律不支持，直接跳过整个形状
            raise UnsupportedShape("填充样式 0x%02X（渐变/位图填充）未支持" % kind)
        fills.append(Fill(index + 1, _read_rgba(reader, has_alpha)))
    return fills


def _read_line_styles(reader, has_alpha, line2=False):
    """线型数组。DefineShape4 用 LINESTYLE2（多 2 字节标记位，可能有斜接因子）。"""
    count = reader.read_u8()
    if count == 0xFF:
        count = reader.read_u16()
    lines = []
    for index in range(count):
        width = reader.read_u16()
        if line2:
            flags = reader.read_u16()
            if (flags >> 3) & 1:
                raise UnsupportedShape("描边使用填充样式（LINESTYLE2 的 HasFillFlag）未支持")
            if ((flags >> 4) & 3) == 2:
                reader.read_u16()  # MiterLimitFactor
        lines.append(Line(index + 1, _read_rgba(reader, has_alpha), width))
    return lines


def parse_shape(payload, tag_code):
    """解析 DefineShape*/DefineShape4 的标签内容 → Shape。"""
    has_alpha = tag_code in (TAG_DEFINE_SHAPE3, TAG_DEFINE_SHAPE4)
    reader = BitReader(payload)
    reader.read_u16()  # shapeId（导出时按标签顺序即可，不需要它）
    bounds = read_rect(reader)
    if tag_code == TAG_DEFINE_SHAPE4:
        read_rect(reader)  # edgeBounds，仅用于绘制优化，导出时忽略
        reader.read_u8()   # 标志位（usesFillWindingRule 等），导出按 even-odd 处理
    shape = Shape()
    shape.bounds = bounds
    shape.fills = _read_fill_styles(reader, has_alpha)
    shape.lines = _read_line_styles(reader, has_alpha, line2=(tag_code == TAG_DEFINE_SHAPE4))

    fill0 = fill1 = line = 0
    pen = (0.0, 0.0)  # 当前位置，twips
    first = None
    while True:
        type_flag = reader.read_ub(1)
        if type_flag == 0:
            reader.read_ub(5)  # EndOfShape，必须为 0
            reader.align()
            break
        new_styles = reader.read_ub(1)
        line_style = reader.read_ub(1)
        fill_style1 = reader.read_ub(1)
        fill_style0 = reader.read_ub(1)
        move_to = reader.read_ub(1)
        if move_to:
            nbits = reader.read_nbits()
            pen = (float(reader.read_sb(nbits)), float(reader.read_sb(nbits)))
            first = pen
        if fill_style0:
            fill0 = reader.read_ub(reader.read_nbits())
        if fill_style1:
            fill1 = reader.read_ub(reader.read_nbits())
        if line_style:
            line = reader.read_ub(reader.read_nbits())
        if new_styles:
            shape.fills = _read_fill_styles(reader, has_alpha)
            shape.lines = _read_line_styles(reader, has_alpha, line2=(tag_code == TAG_DEFINE_SHAPE4))
        # 一段形状记录由多个「边」组成，直到遇到下一条记录头
        while True:
            is_edge = reader.read_ub(1)
            if not is_edge:
                # 回退这一位：它是下一条记录的 TypeFlag
                reader.bit -= 1
                if reader.bit < 0:
                    reader.bit = 7
                    reader.pos -= 1
                break
            straight = reader.read_ub(1)
            if straight:
                numbits = reader.read_ub(4)
                general = reader.read_ub(1)
                if general:
                    dx = reader.read_sb(numbits)
                    dy = reader.read_sb(numbits)
                else:
                    vert = reader.read_ub(1)
                    if vert:
                        dx, dy = 0, reader.read_sb(numbits)
                    else:
                        dx, dy = reader.read_sb(numbits), 0
                end = (pen[0] + dx, pen[1] + dy)
                control = None
            else:
                numbits = reader.read_ub(4)
                cx = pen[0] + reader.read_sb(numbits)
                cy = pen[1] + reader.read_sb(numbits)
                ax = cx + reader.read_sb(numbits)
                ay = cy + reader.read_sb(numbits)
                end = (ax, ay)
                control = (cx, cy)
            shape.edges.append(Edge(pen, end, control, fill0, fill1, line))
            pen = end
    if not shape.edges and shape.fills:
        raise UnsupportedShape("形状没有任何边（无法成环）")
    return shape


# ---------------------------------------------------------------- 边 → 环


def _key(point):
    """把 twips 坐标压成整数键：SWF 里同一点必须逐位相等才能接上。"""
    return (int(round(point[0])), int(round(point[1])))


def build_loops(edges):
    """把一组边接成闭合环；接不上就抛 UnsupportedShape（不画错）。

    参数 edges 是 [(start, end, control)]（方向已按目标填充归一）。
    """
    if not edges:
        return []
    pending = list(edges)
    loops = []
    guard = 0
    while pending:
        guard += 1
        if guard > len(edges) + 8:
            raise UnsupportedShape("边无法接成闭合环（候选消耗异常）")
        start, end, control = pending.pop(0)
        points = [(start, end, control)]
        cursor = end
        while True:
            if _key(cursor) == _key(start):
                break
            found = None
            for index, item in enumerate(pending):
                if _key(item[0]) == _key(cursor):
                    found = (index, item, False)
                    break
                if _key(item[1]) == _key(cursor):
                    found = (index, item, True)
                    break
            if found is None:
                raise UnsupportedShape("边无法接成闭合环（开放路径）")
            index, item, reversed_edge = found
            pending.pop(index)
            if reversed_edge:
                item = (item[1], item[0], item[2])
            points.append(item)
            cursor = item[1]
        loops.append(points)
    return loops


# ---------------------------------------------------------------- SVG 输出


def _fmt(value):
    return ("%.2f" % value).rstrip("0").rstrip(".")


def _rgb_hex(rgba):
    return "#%02x%02x%02x" % (rgba[0], rgba[1], rgba[2])


def _matrix_attr(mat):
    if mat == IDENTITY:
        return ""
    a, b, c, d, tx, ty = mat
    return ' transform="matrix(%s,%s,%s,%s,%s,%s)"' % (
        _fmt(a), _fmt(b), _fmt(c), _fmt(d), _fmt(tx / PX), _fmt(ty / PX))


def shape_to_svg(shape, matrix, warnings, tag_label):
    """把一个 Shape 画成 SVG 片段（填充 + 描边），返回 (片段, 包围盒[minx,miny,maxx,maxy])。

    画完会做一次**自校验**：计算出的几何包围盒必须落在官方 `ShapeBounds`（按变换后）附近，
    超出容差就抛 `UnsupportedShape`——宁可不出图，也不能画出错位的图形。
    """
    fills = {fill.index: fill for fill in shape.fills}
    lines = {line.index: line for line in shape.lines}
    parts = []
    box = [None, None, None, None]

    def track(mat, point):
        x, y = mat_apply(mat, point[0], point[1])
        x /= PX
        y /= PX
        box[0] = x if box[0] is None else min(box[0], x)
        box[1] = y if box[1] is None else min(box[1], y)
        box[2] = x if box[2] is None else max(box[2], x)
        box[3] = y if box[3] is None else max(box[3], y)

    # 填充：按填充样式分组，fill1 是边「左侧」的填充，fill0 是「右侧」的填充
    for index in sorted(fills):
        group = []
        for edge in shape.edges:
            if edge.fill1 == index:
                group.append((edge.start, edge.end, edge.control))
            elif edge.fill0 == index:
                group.append((edge.end, edge.start, edge.control))
        if not group:
            continue
        try:
            loops = build_loops(group)
        except UnsupportedShape as exc:
            warnings.append("%s 填充 #%d 跳过：%s" % (tag_label, index, exc))
            continue
        commands = []
        for loop in loops:
            for step, (start, end, control) in enumerate(loop):
                sx, sy = mat_apply(matrix, start[0], start[1])
                ex, ey = mat_apply(matrix, end[0], end[1])
                if step == 0:
                    commands.append("M%s,%s" % (_fmt(sx / PX), _fmt(sy / PX)))
                if control is None:
                    commands.append("L%s,%s" % (_fmt(ex / PX), _fmt(ey / PX)))
                else:
                    cx, cy = mat_apply(matrix, control[0], control[1])
                    commands.append("Q%s,%s %s,%s" % (_fmt(cx / PX), _fmt(cy / PX),
                                                     _fmt(ex / PX), _fmt(ey / PX)))
                track(matrix, start)
                track(matrix, end)
            commands.append("Z")
        if not commands:
            continue
        fill = fills[index]
        opacity = ""
        if fill.rgba[3] != 255:
            opacity = ' fill-opacity="%s"' % _fmt(fill.rgba[3] / 255.0)
        parts.append('<path d="%s" fill="%s"%s fill-rule="evenodd"/>'
                     % (" ".join(commands), _rgb_hex(fill.rgba), opacity))

    # 描边：只画「有 line 索引」的边；不闭合，按原方向描
    for index in sorted(lines):
        subpaths = []
        for edge in shape.edges:
            if edge.line != index:
                continue
            sx, sy = mat_apply(matrix, edge.start[0], edge.start[1])
            ex, ey = mat_apply(matrix, edge.end[0], edge.end[1])
            if edge.control is None:
                subpaths.append("M%s,%s L%s,%s" % (_fmt(sx / PX), _fmt(sy / PX),
                                                  _fmt(ex / PX), _fmt(ey / PX)))
            else:
                cx, cy = mat_apply(matrix, edge.control[0], edge.control[1])
                subpaths.append("M%s,%s Q%s,%s %s,%s" % (_fmt(sx / PX), _fmt(sy / PX),
                                                        _fmt(cx / PX), _fmt(cy / PX),
                                                        _fmt(ex / PX), _fmt(ey / PX)))
            track(matrix, edge.start)
            track(matrix, edge.end)
        if not subpaths:
            continue
        line = lines[index]
        opacity = ""
        if line.rgba[3] != 255:
            opacity = ' stroke-opacity="%s"' % _fmt(line.rgba[3] / 255.0)
        parts.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s"%s/>'
                     % (" ".join(subpaths), _rgb_hex(line.rgba),
                        _fmt(max(line.width / PX, 0.1)), opacity))
    if box[0] is not None and shape.bounds is not None:
        _self_check(box, shape.bounds, matrix, tag_label)
    return "".join(parts), box


def _self_check(box, bounds, matrix, tag_label):
    """几何包围盒 vs 官方 ShapeBounds：偏差过大就判定解析不可信，跳过而不是画错。"""
    xmin, xmax, ymin, ymax = bounds
    corners = [(xmin, ymin), (xmax, ymax), (xmin, ymax), (xmax, ymin)]
    points = [mat_apply(matrix, x, y) for x, y in corners]
    xs = [p[0] / PX for p in points]
    ys = [p[1] / PX for p in points]
    declared = (min(xs), min(ys), max(xs), max(ys))
    span = max(declared[2] - declared[0], declared[3] - declared[1], 1.0)
    tolerance = max(3.0, span * 0.08)
    diffs = [abs(box[i] - declared[i]) for i in range(4)]
    if max(diffs) > tolerance:
        raise UnsupportedShape(
            "%s 自校验失败：几何包围盒 (%s) 与官方 ShapeBounds (%s) 相差 %s px（容差 %s px）"
            % (tag_label, ", ".join("%.1f" % value for value in box),
               ", ".join("%.1f" % value for value in declared),
               "%.1f" % max(diffs), "%.1f" % tolerance))


# ---------------------------------------------------------------- SWF 容器


def iter_tags(data):
    """遍历 SWF 标签；返回 (code, payload)。签名校验通过 aoqi_client.swf 的容器实现。"""
    from aoqi_client.swf import SwfError, decompress, iter_tags as _iter
    try:
        body = decompress(data)
    except SwfError as exc:
        raise ShapeError("不是有效的 SWF：%s" % exc)
    try:
        for code, payload in _iter(body):
            yield code, payload
    except SwfError as exc:
        raise ShapeError("SWF 标签残缺：%s" % exc)


def read_cxform_alpha(reader):
    """读 CXFORMWITHALPHA；返回 (alpha_multiplier 0-1, 是否有相加项)。"""
    reader.align()
    has_add = reader.read_ub(1)
    has_mult = reader.read_ub(1)
    nbits = reader.read_ub(4)
    mult = [1.0] * 4
    add = [0] * 4
    if has_mult:
        mult = [reader.read_sb(nbits) / 256.0 for _ in range(4)]
    if has_add:
        add = [reader.read_sb(nbits) for _ in range(4)]
    reader.align()
    return max(0.0, min(1.0, mult[3])), any(value != 0 for value in add)


class Symbol(object):
    def __init__(self, char_id, name):
        self.char_id = char_id
        self.name = name


def parse_symbols(data):
    """SymbolClass → [{char_id, name}]。"""
    out = []
    for code, payload in iter_tags(data):
        if code != TAG_SYMBOL_CLASS:
            continue
        count = struct.unpack_from("<H", payload, 0)[0]
        pos = 2
        for _ in range(count):
            if pos + 2 > len(payload):
                raise ShapeError("SymbolClass 标签残缺")
            char_id = struct.unpack_from("<H", payload, pos)[0]
            pos += 2
            end = payload.find(b"\x00", pos)
            if end < 0:
                raise ShapeError("SymbolClass 的名字缺少结尾空字节")
            name = payload[pos:end].decode("utf-8", "replace")
            pos = end + 1
            out.append(Symbol(char_id, name))
    return out


def parse_characters(data):
    """收集 shapes / sprites：{char_id: ('shape', Shape)} 或 {char_id: ('sprite', frames)}。"""
    chars = {}
    for code, payload in iter_tags(data):
        if code in SHAPE_TAGS:
            shape_id = struct.unpack_from("<H", payload, 0)[0]
            try:
                chars[shape_id] = ("shape", parse_shape(payload, code))
            except UnsupportedShape as exc:
                chars[shape_id] = ("unsupported", str(exc))
        elif code == TAG_DEFINE_SPRITE:
            sprite_id, _frames = struct.unpack_from("<HH", payload, 0)
            chars[sprite_id] = ("sprite", _parse_sprite(payload, sprite_id))
    return chars


def _parse_sprite(payload, sprite_id):
    """只保留第 1 帧的显示列表；后续帧若有内容则记在 frames 里供调用方警告。"""
    frames = [[]]
    pos = 4
    while pos + 2 <= len(payload):
        header = struct.unpack_from("<H", payload, pos)[0]
        pos += 2
        code, length = header >> 6, header & 0x3F
        if length == 0x3F:
            length = struct.unpack_from("<I", payload, pos)[0]
            pos += 4
        body = payload[pos:pos + length]
        pos += length
        if code == TAG_END:
            break
        if code == TAG_SHOW_FRAME:
            frames.append([])
            continue
        if code in (TAG_PLACE_OBJECT2, TAG_PLACE_OBJECT3):
            frames[-1].append(_parse_place(code, body))
        elif code == TAG_REMOVE_OBJECT2:
            frames[-1].append({"remove": struct.unpack_from("<H", body, 0)[0]})
    return frames


def _parse_place(code, body):
    """PlaceObject2/3 的显示列表项；标志位按 SWF 规范逐位取（0x20=ClipDepth、0x10=Ratio）。"""
    reader = BitReader(body)
    flags1 = reader.read_u8()
    has_clip_action = bool(flags1 & 0x80)
    has_clip_depth = bool(flags1 & 0x40)
    has_name = bool(flags1 & 0x20)
    has_ratio = bool(flags1 & 0x10)
    has_cxform = bool(flags1 & 0x08)
    has_matrix = bool(flags1 & 0x04)
    has_character = bool(flags1 & 0x02)
    move = bool(flags1 & 0x01)
    flags2 = reader.read_u8() if code == TAG_PLACE_OBJECT3 else 0
    has_filter = bool(flags2 & 0x20)
    has_class_name = bool(flags2 & 0x08)
    depth = reader.read_u16()
    item = {"depth": depth, "move": move}
    if move:
        # Move 只改已有对象的属性，没有新角色可画
        return item
    if has_class_name:
        end = body.find(b"\x00", reader.pos)
        if end < 0:
            raise ShapeError("PlaceObject3 的类名缺少结尾空字节")
        reader.pos = end + 1
        reader.bit = 0
    if has_character:
        item["char_id"] = reader.read_u16()
    if has_matrix:
        item["matrix"] = read_matrix(reader)
    else:
        item["matrix"] = IDENTITY
    if has_cxform:
        alpha, has_add = read_cxform_alpha(reader)
        item["alpha"] = alpha
        item["cxform_add"] = has_add
    if has_ratio:
        reader.read_u16()
    if has_name:
        end = body.find(b"\x00", reader.pos)
        if end < 0:
            raise ShapeError("PlaceObject 的实例名缺少结尾空字节")
        reader.pos = end + 1
    if has_clip_depth:
        reader.read_u16()
    if has_clip_action:
        item["clip"] = True
    if has_filter:
        item["filter"] = True
    return item


def collect_drawing(chars, char_id, matrix, out, warnings, depth=0, label=""):
    """递归展开一个角色的显示列表，把形状按变换累积到 out。"""
    if depth > 8:
        warnings.append("%s 嵌套超过 8 层，已截断" % label)
        return
    char = chars.get(char_id)
    if char is None:
        warnings.append("%s 引用了不存在的角色 %d，已跳过" % (label, char_id))
        return
    kind, value = char
    if kind == "unsupported":
        warnings.append("%s 角色 %d 含未支持的形状样式，已跳过（%s）"
                        % (label, char_id, value or "未知原因"))
        return
    if kind == "shape":
        try:
            text, box = shape_to_svg(value, matrix, warnings, label)
        except UnsupportedShape as exc:
            warnings.append("%s：%s" % (label, exc))
            return
        if text:
            out.append((text, box, matrix))
        return
    frames = value
    if len(frames) > 1 and any(frames[1:]):
        warnings.append("%s 角色 %d 是多帧动画，只画第 1 帧" % (label, char_id))
    for item in frames[0] if frames else []:
        if "remove" in item:
            continue
        if item.get("filter"):
            warnings.append("%s 子角色 %s 带滤镜，已跳过（不画错）" % (label, item.get("char_id")))
            continue
        if item.get("cxform_add"):
            warnings.append("%s 子角色 %s 带颜色相加变换，已跳过（不画错）" % (label, item.get("char_id")))
            continue
        alpha = item.get("alpha", 1.0)
        if alpha <= 0.0:
            continue
        child_matrix = mat_mul(item.get("matrix", IDENTITY), matrix)
        collect_drawing(chars, item.get("char_id"), child_matrix, out, warnings, depth + 1, label)


DEFAULT_SUFFIX_ORDER = ("_B", "_F", "_S", "_L", "_A", "_R", "_N")


def pick_symbol(symbols, suffix_order=DEFAULT_SUFFIX_ORDER):
    """按后缀优先级挑一个符号；返回 (symbol, 说明) 或 (None, 原因)。"""
    if not symbols:
        return None, "SWF 里没有 SymbolClass 符号"
    for suffix in suffix_order:
        for symbol in symbols:
            if symbol.name.endswith(suffix):
                return symbol, "按后缀优先级选中 %s" % suffix
    return symbols[0], "没有匹配的后缀，退回第一个符号 %s" % symbols[0].name


def ordered_symbols(symbols, suffix_order=DEFAULT_SUFFIX_ORDER):
    """按后缀优先级排好的候选符号（同优先级按名字排序，保证可重复）。"""
    chosen = []
    for suffix in suffix_order:
        for symbol in sorted(symbols, key=lambda item: item.name):
            if symbol.name.endswith(suffix) and symbol not in chosen:
                chosen.append(symbol)
    for symbol in sorted(symbols, key=lambda item: item.name):
        if symbol not in chosen:
            chosen.append(symbol)
    return chosen


def export_swf_to_svg(data, suffix_order=DEFAULT_SUFFIX_ORDER, width=None, height=None):
    """把一个 SWF 里最合适的符号导出成 SVG 文本。

    先按后缀优先级试（`_B` 布阵 → `_F` 战斗 → `_S` 小图 → `_L` 大图 → `_A`/`_R`/`_N`），
    某个符号画不出东西就换下一个；全部画不出才返回 `empty=True`。
    返回 dict：{svg, symbol, char_id, width, height, warnings, empty, reason}
    """
    chars = parse_characters(data)
    symbols = parse_symbols(data)
    if not symbols:
        raise ShapeError("SWF 里没有 SymbolClass 符号")
    all_warnings = []
    tried = []
    for symbol in ordered_symbols(symbols, suffix_order):
        warnings = []
        out = []
        collect_drawing(chars, symbol.char_id, IDENTITY, out, warnings, label=symbol.name)
        tried.append(symbol.name)
        all_warnings.extend(text for text in warnings if text not in all_warnings)
        boxes = [box for _text, box, _mat in out if box and box[0] is not None]
        if not out or not boxes:
            continue
        min_x = min(box[0] for box in boxes)
        min_y = min(box[1] for box in boxes)
        max_x = max(box[2] for box in boxes)
        max_y = max(box[3] for box in boxes)
        box_w = max(max_x - min_x, 0.01)
        box_h = max(max_y - min_y, 0.01)
        # 输出尺寸：默认按包围盒的实际像素大小；调用方也可指定画布尺寸（等比 contain）
        out_w = box_w
        out_h = box_h
        if width and height:
            scale = min(width / box_w, height / box_h)
            out_w, out_h = box_w * scale, box_h * scale
            pad_x = (width - out_w) / 2.0
            pad_y = (height - out_h) / 2.0
        else:
            pad_x = pad_y = 0.0
        body = ['<?xml version="1.0" encoding="UTF-8"?>']
        body.append('<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
                    'viewBox="%s %s %s %s" role="img" aria-label="%s">'
                    % (_fmt(width or out_w), _fmt(height or out_h),
                       _fmt(min_x - pad_x), _fmt(min_y - pad_y),
                       _fmt(width or out_w), _fmt(height or out_h), symbol.name))
        body.extend(text for text, _box, _mat in out)
        body.append("</svg>")
        return {"svg": "\n".join(body), "symbol": symbol.name, "char_id": symbol.char_id,
                "width": width or round(out_w, 2), "height": height or round(out_h, 2),
                "warnings": all_warnings, "empty": False,
                "reason": "选中 %s（试过：%s）" % (symbol.name, "、".join(tried))}
    return {"svg": None, "symbol": tried[0] if tried else None,
            "char_id": None, "width": 0, "height": 0, "warnings": all_warnings,
            "empty": True, "reason": "全部符号都画不出内容（试过：%s）" % "、".join(tried)}


# ---------------------------------------------------------------- 位图导出（PNG / JPG）


class Bitmap(object):
    """一个解码好的位图：要么是 RGBA 像素（可编码成 PNG），要么是现成的 JPEG 字节。"""

    def __init__(self, tag, char_id, width, height, rgba=None, jpeg=None, source=""):
        self.tag = tag
        self.char_id = char_id
        self.width = width
        self.height = height
        self.rgba = rgba
        self.jpeg = jpeg
        self.source = source or _BITMAP_TAG_NAMES.get(tag, "标签%d" % tag)

    @property
    def area(self):
        return self.width * self.height

    @property
    def has_alpha(self):
        return self.rgba is not None


_BITMAP_TAG_NAMES = {
    TAG_DEFINE_BITS_LOSSLESS: "DefineBitsLossless",
    TAG_DEFINE_BITS_LOSSLESS2: "DefineBitsLossless2",
    TAG_DEFINE_BITS_JPEG2: "DefineBitsJPEG2",
    TAG_DEFINE_BITS_JPEG3: "DefineBitsJPEG3",
    TAG_DEFINE_BITS_JPEG4: "DefineBitsJPEG4",
}


def _png_chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def encode_png(width, height, rgba):
    """RGBA 像素（bytes，长度 width*height*4）→ PNG 字节（8 位真彩 + alpha，过滤 0）。"""
    if len(rgba) != width * height * 4:
        raise ShapeError("PNG 编码失败：像素字节数 %d 与 %d×%d 不符" % (len(rgba), width, height))
    raw = bytearray()
    stride = width * 4
    for row in range(height):
        raw.append(0)  # 过滤类型 None
        raw += rgba[row * stride:(row + 1) * stride]
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _png_chunk(b"IEND", b""))


def _unpremultiply(rgba):
    """DefineBitsLossless2 的 32 位像素是预乘 alpha 的 ARGB，转回非预乘 RGBA。"""
    out = bytearray(len(rgba))
    for index in range(0, len(rgba), 4):
        a = rgba[index + 3]
        if a == 0 or a == 255:
            out[index:index + 4] = rgba[index:index + 4]
            continue
        out[index] = min(255, (rgba[index] * 255 + a // 2) // a)
        out[index + 1] = min(255, (rgba[index + 1] * 255 + a // 2) // a)
        out[index + 2] = min(255, (rgba[index + 2] * 255 + a // 2) // a)
        out[index + 3] = a
    return bytes(out)


def _row_stride(width, bytes_per_pixel):
    """SWF 位图行按 4 字节对齐（32 位格式天然对齐）。"""
    if bytes_per_pixel == 4:
        return width * 4
    return ((width * bytes_per_pixel + 3) // 4) * 4


def decode_lossless(payload, has_alpha):
    """DefineBitsLossless(20) / Lossless2(36) → Bitmap。不支持就抛 UnsupportedShape。"""
    if len(payload) < 8:
        raise UnsupportedShape("位图标签太短（%d 字节）" % len(payload))
    char_id, fmt, width, height = struct.unpack_from("<HBHH", payload, 0)
    if width == 0 or height == 0:
        raise UnsupportedShape("位图尺寸为 0（%d×%d）" % (width, height))
    # 头部是 CharacterID(2) + BitmapFormat(1) + Width(2) + Height(2) = 7 字节；
    # 只有 8 位格式在 7 处多一个「颜色表长度」字节（此前误当成固定 8 字节，导致 zlib 头被跳过）
    offset = 7
    palette = None
    if fmt == 3:
        if len(payload) < offset + 1:
            raise UnsupportedShape("8 位位图缺少颜色表长度")
        count = payload[offset] + 1
        offset += 1
        entry = 4 if has_alpha else 3
        table_bytes = count * entry
        padded = ((table_bytes + 3) // 4) * 4
        if len(payload) < offset + padded:
            raise UnsupportedShape("8 位位图的颜色表被截断")
        palette = []
        for index in range(count):
            base = offset + index * entry
            if has_alpha:
                palette.append(tuple(payload[base:base + 4]))
            else:
                palette.append((payload[base], payload[base + 1], payload[base + 2], 255))
        offset += padded
    elif fmt not in (4, 5):
        raise UnsupportedShape("位图格式 %d 未支持（只支持 3/4/5）" % fmt)
    elif fmt == 4 and has_alpha:
        raise UnsupportedShape("Lossless2 的 15 位格式在规范里不合法")
    try:
        pixels = zlib.decompress(payload[offset:])
    except zlib.error as exc:
        raise UnsupportedShape("位图 zlib 解压失败：%s" % exc)
    if fmt == 3:
        stride = _row_stride(width, 1)
        need = stride * height
        if len(pixels) < need:
            raise UnsupportedShape("8 位位图像素数不足（%d < %d）" % (len(pixels), need))
        rgba = bytearray()
        for row in range(height):
            base = row * stride
            for column in range(width):
                rgba += bytes(palette[pixels[base + column]])
        return Bitmap(TAG_DEFINE_BITS_LOSSLESS2 if has_alpha else TAG_DEFINE_BITS_LOSSLESS,
                      char_id, width, height, rgba=bytes(rgba))
    if fmt == 4:
        stride = _row_stride(width, 2)
        need = stride * height
        if len(pixels) < need:
            raise UnsupportedShape("15 位位图像素数不足（%d < %d）" % (len(pixels), need))
        rgba = bytearray()
        for row in range(height):
            base = row * stride
            for column in range(width):
                value = struct.unpack_from("<H", pixels, base + column * 2)[0]
                r = (value >> 10) & 0x1F
                g = (value >> 5) & 0x1F
                b = value & 0x1F
                rgba += bytes((r * 255 // 31, g * 255 // 31, b * 255 // 31, 255))
        return Bitmap(TAG_DEFINE_BITS_LOSSLESS, char_id, width, height, rgba=bytes(rgba))
    stride = width * 4
    need = stride * height
    if len(pixels) < need:
        raise UnsupportedShape("32 位位图像素数不足（%d < %d）" % (len(pixels), need))
    rgba = bytearray()
    for row in range(height):
        base = row * stride
        for column in range(width):
            a, r, g, b = pixels[base + column * 4:base + column * 4 + 4]
            rgba += bytes((r, g, b, a if has_alpha else 255))
    return Bitmap(TAG_DEFINE_BITS_LOSSLESS2 if has_alpha else TAG_DEFINE_BITS_LOSSLESS,
                  char_id, width, height, rgba=_unpremultiply(bytes(rgba)) if has_alpha else bytes(rgba))


def jpeg_size(data):
    """从 JPEG 头里读宽高（只扫 SOFn 段）；读不到返回 None。"""
    index = data.find(b"\xff\xd8")
    if index < 0:
        return None
    pos = index + 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > len(data):
            return None
        length = struct.unpack_from(">H", data, pos)[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if pos + 7 > len(data):
                return None
            height, width = struct.unpack_from(">HH", data, pos + 3)
            return width, height
        pos += length
    return None


def decode_jpeg_tag(code, payload):
    """DefineBitsJPEG2/3/4 → Bitmap（保留原始 JPEG 字节；JPEG3/4 的 alpha 通道丢弃）。"""
    if len(payload) < 6:
        raise UnsupportedShape("JPEG 位图标签太短（%d 字节）" % len(payload))
    char_id = struct.unpack_from("<H", payload, 0)[0]
    if code == TAG_DEFINE_BITS_JPEG2:
        image = payload[2:]
    elif code == TAG_DEFINE_BITS_JPEG3:
        alpha_offset = struct.unpack_from("<I", payload, 2)[0]
        image = payload[6:6 + alpha_offset]
    else:
        alpha_offset = struct.unpack_from("<I", payload, 2)[0]
        image = payload[8:8 + alpha_offset]
    if not image.startswith(b"\xff\xd8"):
        raise UnsupportedShape("JPEG 位图数据没有 JPEG 头（前 4 字节 %r）" % image[:4])
    size = jpeg_size(image)
    if not size:
        raise UnsupportedShape("读不出 JPEG 尺寸")
    return Bitmap(code, char_id, size[0], size[1], jpeg=image)


def decode_bitmaps(data):
    """收集 SWF 里所有能解码的位图 → [Bitmap]；解不了的在 warnings 里由调用方汇总。"""
    bitmaps = []
    for code, payload in iter_tags(data):
        if code not in BITMAP_TAGS:
            continue
        try:
            if code in (TAG_DEFINE_BITS_LOSSLESS, TAG_DEFINE_BITS_LOSSLESS2):
                bitmaps.append(decode_lossless(payload, code == TAG_DEFINE_BITS_LOSSLESS2))
            else:
                bitmaps.append(decode_jpeg_tag(code, payload))
        except UnsupportedShape:
            continue
    return bitmaps


def export_best_bitmap(data, min_size=150, max_side=900, max_bytes=50000, target=224):
    """挑一张「精灵自己的美术」导出：peticon 里带 alpha 的位图多是特效/道具，
    真正的精灵美术是 **JPEG3 海报**（200–800 px 的整幅立绘）。选它的规则：

    1. JPEG（JPEG2/3/4）里，短边 ≥ min_size、长边 ≤ max_side、长宽比 0.55–1.8、字节数 ≤ max_bytes；
    2. 满足条件时取面积最大的那张；否则放宽字节限制取最大；仍没有就退到任意 JPEG；
    3. 完全没有 JPEG 时，退到带 alpha 的 PNG 位图（多半是特效，标注出来）。

    返回 dict：{data, ext, width, height, source, kind, char_id, warnings, empty, alpha}
    """
    warnings = []
    bitmaps = decode_bitmaps(data)
    if not bitmaps:
        return {"data": None, "ext": None, "width": 0, "height": 0, "source": None,
                "kind": None, "char_id": None, "warnings": ["没有任何可解码的位图标签"],
                "empty": True, "alpha": False}

    def aspect_ok(item):
        ratio = item.width / float(item.height or 1)
        return 0.55 <= ratio <= 1.8

    jpegs = [item for item in bitmaps if item.jpeg is not None]
    # 只要「像精灵立绘」的：JPEG3/4（带 alpha，官方立绘就是它）或足够方的 JPEG2
    strict = [item for item in jpegs
              if min(item.width, item.height) >= min_size and max(item.width, item.height) <= max_side
              and aspect_ok(item) and len(item.jpeg) <= max_bytes
              and (item.source in ("DefineBitsJPEG3", "DefineBitsJPEG4")
                   or 0.75 <= item.width / float(item.height or 1) <= 1.35)]
    pool = strict
    if not pool:
        # 只有横幅/特效/道具贴图时不导出：那不是这只精灵的头像，硬塞进界面等于画错
        return {"data": None, "ext": None, "width": 0, "height": 0, "source": None,
                "kind": None, "char_id": None, "empty": True, "alpha": False,
                "warnings": ["没有像精灵立绘的位图（%d 张位图全是横幅/特效/道具）" % len(bitmaps)]}
    if not pool:
        return {"data": None, "ext": None, "width": 0, "height": 0, "source": None,
                "kind": None, "char_id": None, "empty": True, "alpha": False,
                "warnings": ["没有像精灵立绘的位图（%d 张位图全是横幅/特效/道具）" % len(bitmaps)]}
    # 在合格海报里挑「短边最接近 target（默认 256，头像槽位够用）」的那张，避免把 1500px
    # 的巨幅立绘塞进前端；同距离时取面积大的。
    pool.sort(key=lambda item: (abs(min(item.width, item.height) - target), -item.area, item.char_id))
    best = pool[0]
    if best.source in ("DefineBitsJPEG3", "DefineBitsJPEG4"):
        warnings.append("%s 图里带 alpha 通道，本轮不解 JPEG 像素，只能落成 .jpg（底色会保留）"
                        % best.source)
    return {"data": best.jpeg, "ext": "jpg", "width": best.width, "height": best.height,
            "source": best.source, "kind": "poster", "char_id": best.char_id,
            "warnings": warnings, "empty": False, "alpha": False}
