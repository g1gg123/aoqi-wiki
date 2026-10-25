# -*- coding: utf-8 -*-
"""界面指纹校准：在「常驻区」挑多帧稳定的色块，重写 state_probes.json 里的一个状态。

为什么不在顶部挑：大厅顶部那排是每周换的活动横幅。之前的指纹点挑在那儿，
活动一换就判不出大厅（2026-10-24 连续三次「退出码 2」的根因）——等于把
每周更换的广告图当成了身份证明。现在只在底部按钮栏、左侧功能栏这类
只有大改版才会动的地方采样，并且用「块平均色」而不是单像素。

用法（**管理员 PowerShell**，先把游戏停到要校准的界面）：
    python tools/arena_rank/calibrate_states.py lobby
    python tools/arena_rank/calibrate_states.py arena --frames 8 --want 16
    python tools/arena_rank/calibrate_states.py lobby --from-bmp tmp/lobby.bmp   # 单帧应急
    python tools/arena_rank/calibrate_states.py lobby --dry-run                  # 只看候选

低权限进程取窗口像素会被 UIPI 拦（PrintWindow 返回 0），所以真机校准必须管理员。
"""
import argparse
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from arena_rank import ui, win32
except ImportError:  # 直接当脚本运行
    import ui  # type: ignore
    import win32  # type: ignore

TOLERANCE = 30          # 块平均色的容差（曼哈顿距离）
NEGATIVE_MIN_DELTA = 60 # 反例帧里同一块的颜色至少要差这么多，才算「能把目标界面和别的界面分开」

# 大厅的常驻区白名单（内容坐标，左/上/右/下）。
#
# 2026-10-24 第二次失效的教训：原来的白名单是两大块（左侧栏 0~72×214~376、底部 70~960×466~556），
# 图标之间的空隙和底栏上方其实是**地图场景背景**（草地、天空、广场地面），底栏本身也是半透明
# 浮在场景上的。同一个场景里多帧当然稳定，人物一换地图（天使圣地 → 奥奇广场）就 0/14 命中。
# 现在只在**每个按钮图标中心附近 17×17 的小框**里取点（避开聊天/邮箱的红色数字角标），
# 用一个场景校准、换另一个场景检验能 12/12 命中。校准大厅时仍建议给两个以上不同地图的截图。
def _box(x, y, half=8):
    return (x - half, y - half, x + half + 1, y + half + 1)


LOBBY_ZONES = (
    # 左侧「每周竞技」图标（点击链本来就要点它）
    (_box(38, 212),),
    # 底部按钮栏：聊天 / 邮箱 / 联盟 / 排行 / 好友 / 地图 / 人物 / 精灵 / 战术 / 养成 / 农场
    tuple(_box(x, y) for x, y in ((156, 528), (220, 526), (272, 524), (332, 524),
                                   (392, 526), (480, 517), (564, 526), (624, 526),
                                   (684, 524), (749, 524), (810, 524))),
)
LOBBY_REGIONS = tuple(box for zone in LOBBY_ZONES for box in zone)
SAFE_REGIONS = LOBBY_REGIONS  # 兼容旧名
# 其他界面（竞技场、榜单、弹窗……）整块是不透明 UI，全画面都可选，靠反例帧剔除共有部分。
FULL_REGIONS = ((0, 0, 960, 560),)


def regions_for(state):
    """某状态的取点区域：大厅只在常驻 UI 上取，其他界面全画面。"""
    return LOBBY_REGIONS if normalize_state(state) == "lobby" else FULL_REGIONS


def zones_for(state):
    """某状态的分区（每区是若干小框），给分区门槛用。"""
    return LOBBY_ZONES if normalize_state(state) == "lobby" else (FULL_REGIONS,)


def normalize_state(text):
    """状态名清洗：去掉首尾空白。

    交互输入（`.cmd` 里的 `set /p`）可能带尾随回车/空格，不清洗会写成
    `"arena_detail\\r"` 这种永远匹配不到的状态名。
    """
    return str(text if text is not None else "").strip()


def in_safe_region(x, y, regions=None):
    """(x, y) 是否落在常驻区白名单内。"""
    for left, top, right, bottom in (regions if regions is not None else SAFE_REGIONS):
        if left <= x < right and top <= y < bottom:
            return True
    return False


def block_stats(pixels, x, y, size, offset=(0, 0)):
    """块的平均色与块内极差；块有任何部分出界返回 `(None, None)`。

    极差用来排除文字/图标边缘这类高对比块：那种块的平均色会随文字内容漂。
    """
    width, height, bits = pixels
    span = max(int(size), 1)
    border = span // 2 if span > 1 else 0
    left = int(x + offset[0]) - border
    top = int(y + offset[1]) - border
    right = left + span
    bottom = top + span
    if left < 0 or top < 0 or right > width or bottom > height:
        return None, None
    if span == 1:
        index = (top * width + left) * 4
        color = (bits[index + 2], bits[index + 1], bits[index])
        return color, 0
    total_red = total_green = total_blue = 0
    min_red = min_green = min_blue = 255
    max_red = max_green = max_blue = 0
    for row in range(top, bottom):
        base = row * width
        for column in range(left, right):
            index = (base + column) * 4
            blue, green, red = bits[index], bits[index + 1], bits[index + 2]
            total_blue += blue
            total_green += green
            total_red += red
            if red < min_red:
                min_red = red
            if red > max_red:
                max_red = red
            if green < min_green:
                min_green = green
            if green > max_green:
                max_green = green
            if blue < min_blue:
                min_blue = blue
            if blue > max_blue:
                max_blue = blue
    count = span * span
    average = (total_red // count, total_green // count, total_blue // count)
    spread = max(max_red - min_red, max_green - min_green, max_blue - min_blue)
    return average, spread


def _color_delta(color_a, color_b):
    return (abs(color_a[0] - color_b[0]) + abs(color_a[1] - color_b[1])
            + abs(color_a[2] - color_b[2]))


def _distance(point_a, point_b):
    return max(abs(point_a[0] - point_b[0]), abs(point_a[1] - point_b[1]))


def pick_points(frames, want=14, size=12, offset=(8, 31), min_gap=None,
                max_spread=None, max_frame_delta=10, regions=None, step=None,
                negatives=None, min_negative_delta=NEGATIVE_MIN_DELTA):
    """在多帧图像的常驻区里挑「块内低对比 + 跨帧稳定」的色块。

    `frames` 是若干 `(宽, 高, BGRA 自上而下字节)`；返回探针点数组
    `[[x, y, [r, g, b], 容差, size], ...]`，点之间至少相距 `min_gap` 像素。

    块内极差只做「优先级」和上限：渐变底栏的块极差本来就大，硬性要求纯色会挑不出点；
    真正决定能不能用的是跨帧稳定——跨帧平均色变了的块一律不要。
    `max_spread=None`：多帧时不限块内极差（图标本身对比就高，跨帧稳定 + 反例已经够把关），
    单帧时没法验证稳定，退回旧上限 96。
    候选不足时返回会更少（不抛异常），由调用方判断够不够用。

    `negatives`：别的界面的截图（反例）。某块在任一反例里与目标色差不到
    `min_negative_delta`，说明它分不开两个界面（比如两边都有的底栏），不要。
    """
    if not frames:
        return []
    regions = tuple(regions if regions is not None else SAFE_REGIONS)
    if max_spread is None:
        max_spread = 255 if len(frames) > 1 else 96
    span = max(int(size), 2)
    step = max(int(step or span // 2), 2)
    border = span // 2
    gap = min_gap if min_gap is not None else max(span * 2, 20)
    candidates = []
    for left, top, right, bottom in regions:
        # 起点对齐到 step 的整数倍，避免每次校准点在不同位置来回跳
        start_x = left + border + ((step - (left + border) % step) % step)
        start_y = top + border + ((step - (top + border) % step) % step)
        for y in range(start_y, bottom - border, step):
            for x in range(start_x, right - border, step):
                colors = []
                spread = 0
                unstable = False
                for pixels in frames:
                    average, frame_spread = block_stats(pixels, x, y, span, offset)
                    if average is None or frame_spread > max_spread:
                        unstable = True
                        break
                    colors.append(average)
                    spread = max(spread, frame_spread)
                if unstable:
                    continue
                base = colors[0]
                if any(_color_delta(color, base) > max_frame_delta for color in colors[1:]):
                    continue
                if _matches_negative(negatives or (), x, y, span, offset, base,
                                     min_negative_delta):
                    continue
                candidates.append({"x": x, "y": y, "color": base, "spread": spread})
    # 按常驻区分桶，桶内「块内越平整越优先」；同分按坐标固定顺序，保证重复校准结果一致。
    # 选点时各区域轮流取：某一类区域整块改版时，另一类还能撑住门槛。
    buckets = []
    for region_index, (left, top, right, bottom) in enumerate(regions):
        items = [item for item in candidates
                 if left <= item["x"] < right and top <= item["y"] < bottom]
        items.sort(key=lambda item: (item["spread"], item["y"], item["x"]))
        for item in items:
            item["region"] = region_index
        if items:
            buckets.append(items)
    picked = []
    while buckets and len(picked) < want:
        progressed = False
        for items in buckets:
            if not items or len(picked) >= want:
                continue
            chosen = None
            for candidate in items:
                if all(_distance((candidate["x"], candidate["y"]),
                                 (item["x"], item["y"])) >= gap for item in picked):
                    chosen = candidate
                    break
            if chosen is not None:
                items.remove(chosen)
                picked.append(chosen)
                progressed = True
        if not progressed:
            break
    picked.sort(key=lambda item: (item["region"], item["y"], item["x"]))
    return [[item["x"], item["y"], list(item["color"]), TOLERANCE, span] for item in picked]


def _matches_negative(negatives, x, y, span, offset, color, min_delta):
    """反例帧里该块是否和目标色太像（出界的反例不算）。"""
    for pixels in negatives:
        average, _spread = block_stats(pixels, x, y, span, offset)
        if average is not None and _color_delta(average, color) < min_delta:
            return True
    return False


def required_for(count):
    """命中门槛：约 45%，至少 3 个，不超过点数（0 个点就是 0）。"""
    count = int(count)
    if count <= 0:
        return 0
    return max(3, min(count, int(count * 0.45 + 0.5)))


def group_required_for(count):
    """单个常驻区的门槛：约 40%，至少 1 个，不超过该区点数。"""
    count = int(count)
    if count <= 0:
        return 0
    return max(1, min(count, int(count * 0.4 + 0.5)))


def region_groups(points, zones=None):
    """按分区把点分组（`[{"required": n, "count": m}, ...]`），给分区门槛用。

    `zones` 每项是若干小框（`(左, 上, 右, 下)`），点落在任一框里就算该区；也接受单个框。
    前提：`points` 已按区域顺序排好（`pick_points` 就是这么返回的），所以每组是连续的。
    """
    groups = []
    for zone in (zones if zones is not None else LOBBY_ZONES):
        boxes = (zone,) if zone and isinstance(zone[0], int) else tuple(zone)
        count = sum(1 for point in points if in_safe_region(point[0], point[1], boxes))
        if count:
            groups.append({"required": group_required_for(count), "count": count})
    return groups


def _normalize_point(item):
    """`[x, y, [r,g,b], 容差?, size?]` → 补齐成 5 项列表；坏点返回 None。"""
    if not isinstance(item, (list, tuple)) or len(item) < 3:
        return None
    color = item[2]
    if not isinstance(color, (list, tuple)) or len(color) != 3:
        return None
    tolerance = item[3] if len(item) > 3 and item[3] is not None else ui.DEFAULT_TOLERANCE
    size = item[4] if len(item) > 4 and item[4] is not None else ui.DEFAULT_BLOCK
    try:
        return [int(item[0]), int(item[1]),
                [int(color[0]), int(color[1]), int(color[2])],
                int(tolerance), int(size)]
    except (TypeError, ValueError):
        return None


def to_v2(document):
    """任意版本的指纹内容 → v2 文档（旧格式顺手升级成「单像素 + min(4, 点数)」的门槛）。"""
    offset = [8, 31]
    if isinstance(document, dict) and document.get("version") == 2 \
            and isinstance(document.get("states"), dict):
        source = document["states"]
        legacy = False
        raw_offset = document.get("offset")
        if isinstance(raw_offset, (list, tuple)) and len(raw_offset) == 2:
            offset = [int(raw_offset[0]), int(raw_offset[1])]
    elif isinstance(document, dict):
        source = document
        legacy = True
    else:
        source, legacy = {}, True
    states = {}
    for state, value in source.items():
        if legacy:
            items = value if isinstance(value, (list, tuple)) else []
            required = min(4, len(items))
        else:
            if not isinstance(value, dict):
                continue
            items = value.get("points") or []
            required = value.get("required")
            if not isinstance(required, int) or required < 1:
                required = max(3, len(items) // 2)
        points = []
        for item in items:
            point = _normalize_point(item)
            if point is not None:
                points.append(point)
        if not points:
            continue
        entry = {"required": int(required), "points": points}
        if not legacy and isinstance(value.get("groups"), (list, tuple)):
            groups = []
            for item in value["groups"]:
                if not isinstance(item, dict):
                    continue
                count = item.get("count")
                if not isinstance(count, int) or count < 1:
                    continue
                need = item.get("required")
                if not isinstance(need, int) or need < 1:
                    need = max(1, count // 2)
                groups.append({"required": int(need), "count": int(count)})
            if groups:
                entry["groups"] = groups
        states[str(state)] = entry
    return {"version": 2, "offset": offset, "states": states}


def merge_state_points(document, state, points, required, offset=None, groups=None):
    """把某个状态的新点写进 v2 文档；其他状态原样保留，返回新文档（不改入参）。"""
    merged = to_v2(document)
    if offset is not None:
        merged["offset"] = [int(offset[0]), int(offset[1])]
    entry = {"required": int(required), "points": [list(point) for point in points]}
    if groups:
        entry["groups"] = [dict(item) for item in groups]
    merged["states"][str(state)] = entry
    return merged


def read_bmp(path):
    """读 32 位 BMP，返回 (宽, 高, BGRA 自上而下字节)；兼容两种行序。"""
    with open(path, "rb") as stream:
        data = stream.read()
    if data[:2] != b"BM":
        raise ValueError("不是 BMP：%s" % path)
    width = struct.unpack_from("<i", data, 18)[0]
    height = struct.unpack_from("<i", data, 22)[0]
    bpp = struct.unpack_from("<H", data, 28)[0]
    if bpp != 32:
        raise ValueError("只支持 32 位 BMP（当前 %d 位）" % bpp)
    offset = struct.unpack_from("<I", data, 10)[0]
    pixels = data[offset:offset + width * abs(height) * 4]
    if len(pixels) != width * abs(height) * 4:
        raise ValueError("BMP 像素数据不完整")
    if height > 0:  # 正高度 = 自下而上
        rows = [pixels[y * width * 4:(y + 1) * width * 4] for y in range(height)]
        pixels = b"".join(reversed(rows))
    return width, abs(height), pixels


def capture_frames(count=6, interval=0.35, title=None):
    """抓 `count` 帧整窗像素；返回 `(hwnd, frames)`。"""
    win32.enable_dpi_awareness()
    hwnd = win32.find_window(title or win32.default_game_title())
    frames = []
    for index in range(max(int(count), 1)):
        if index:
            time.sleep(max(float(interval), 0.0))
        frames.append(ui.render_pixels(hwnd))
    return hwnd, frames


def write_probes(path, document):
    """原子写指纹文件（先写 `.tmp` 再替换，写一半失败不会破坏旧文件）。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(document, stream, ensure_ascii=False, indent=1)
        stream.write("\n")
    os.replace(temporary, path)


def _load_document(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return {}


def _parse_offset(text):
    parts = [item.strip() for item in str(text or "").split(",") if item.strip()]
    if len(parts) != 2:
        raise ValueError("--offset 要写成「8,31」这种")
    return (int(parts[0]), int(parts[1]))


def _is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 非 Windows 就当没有管理员
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="校准界面指纹（只在常驻区挑点）")
    parser.add_argument("state", help="要校准的状态名，例如 lobby / arena / paiwei_rank")
    parser.add_argument("--frames", type=int, default=6, help="抓几帧（默认 6）")
    parser.add_argument("--interval", type=float, default=0.35, help="帧间隔秒（默认 0.35）")
    parser.add_argument("--want", type=int, default=14, help="最多挑几个点（默认 14）")
    parser.add_argument("--size", type=int, default=12, help="块边长（默认 12）")
    parser.add_argument("--from-bmp", action="append", default=None,
                        help="从一张或多张 BMP 校准（可重复，多帧更稳；不抓窗口）")
    parser.add_argument("--negative-bmp", action="append", default=None,
                        help="反例截图（别的界面，可重复）：在反例里颜色也对得上的点不要")
    parser.add_argument("--offset", default="8,31", help="内容偏移，默认 8,31")
    parser.add_argument("--file", default=None, help="指纹文件路径（默认 tools/arena_rank/state_probes.json）")
    parser.add_argument("--title", default=None, help="窗口标题子串（默认 My奥奇传说Pro）")
    parser.add_argument("--dry-run", action="store_true", help="只打印候选，不写文件")
    parser.add_argument("--force", action="store_true",
                        help="旧指纹对不上也照样校准（确认游戏确实停在目标界面时用）")
    args = parser.parse_args(argv)
    args.state = normalize_state(args.state)
    if not args.state:                       # 交互输入直接回车：按大厅处理
        print("没给状态名，按 lobby（大厅）处理。")
        args.state = "lobby"

    path = args.file or os.path.join(HERE, "state_probes.json")
    try:
        offset = _parse_offset(args.offset)
    except ValueError as exc:
        print(exc)
        return 2

    try:
        negatives = [read_bmp(item) for item in (args.negative_bmp or [])]
    except (OSError, ValueError) as exc:
        print("读反例 BMP 失败：%s" % exc)
        return 2
    if args.state == "lobby":
        print("提示：大厅背景是地图场景，会随人物所在地图变化；"
              "请尽量用两个以上不同地图的截图校准，并给出别的界面当 --negative-bmp。")

    frames = []
    if args.from_bmp:
        try:
            frames = [read_bmp(item) for item in args.from_bmp]
        except (OSError, ValueError) as exc:
            print("读 BMP 失败：%s" % exc)
            return 2
        print("从 BMP 校准：%d 帧（%dx%d），偏移 %s；%s"
              % (len(frames), frames[0][0], frames[0][1], offset,
                 "、".join(os.path.basename(item) for item in args.from_bmp)))
    else:
        if not _is_admin():
            print("真机校准需要管理员权限：请在「以管理员身份运行」的 PowerShell 里执行。")
            print("低权限进程取窗口像素会被拦（PrintWindow 返回 0），这是 Windows 的限制。")
            return 2
        try:
            hwnd, frames = capture_frames(args.frames, args.interval, args.title)
            offset = ui._content_offset(hwnd)  # noqa: SLF001 内部函数，校准需要真实偏移
        except Exception as exc:  # noqa: BLE001 找不到窗口/抓图失败都给中文原因
            print("抓图失败：%s" % exc)
            print("请确认游戏已启动、没有最小化，并把窗口内容区保持在 960×560。")
            return 2
        print("抓到 %d 帧（%dx%d），内容偏移 %s，窗口标题：%s"
              % (len(frames), frames[0][0], frames[0][1], offset, win32.window_title(hwnd)))
        # 防呆：旧指纹都认不出这个界面时，先别把别的页面标成大厅/竞技场
        hits, total, need = ui.probe_state(hwnd, args.state, pixels=frames[0], offset=offset)
        if need and hits < need and not args.force:
            print("警告：当前画面和旧的「%s」指纹只有 %d/%d 命中（需要 %d）。"
                  % (args.state, hits, total, need))
            print("如果游戏确实停在这个界面（只是指纹过期了），加 --force 再跑一次；")
            print("如果不在，请先把游戏切到该界面。")
            return 2

    regions = regions_for(args.state)
    points = pick_points(frames, want=args.want, size=args.size, offset=offset,
                         regions=regions, negatives=negatives)
    print("稳定且能和反例区分的色块：%d 个（反例 %d 帧）" % (len(points), len(negatives)))
    for point in points:
        print("  (%3d, %3d) 颜色 %s" % (point[0], point[1], point[2]))
    if len(points) < 4:
        print("候选太少（%d < 4），不写文件。" % len(points))
        print("可能原因：游戏不在目标界面、窗口尺寸不对、或常驻区被弹窗盖住了。")
        return 2

    required = required_for(len(points))
    groups = region_groups(points, zones_for(args.state))
    document = merge_state_points(_load_document(path), args.state, points, required,
                                  offset=offset, groups=groups)
    if args.dry_run:
        print("--dry-run：不写文件（本来会写 %s，门槛 %d/%d，分区 %s）。"
              % (path, required, len(points), groups))
        return 0
    write_probes(path, document)
    print("已写入 %s：状态「%s」%d 个点，门槛 %d（%.0f%%），分区 %s。"
          % (path, args.state, len(points), required,
             100.0 * required / len(points),
             "、".join("%d/%d" % (item["required"], item["count"]) for item in groups)))
    print("下一步：跑一次「5 人试点」确认界面校验正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
