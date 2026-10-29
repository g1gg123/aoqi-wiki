# -*- coding: utf-8 -*-
"""官方 faceId 映射：raceId → 真实 faceId → peticon 资源路径（离线纯函数）。

本模块把 t1 的反编译结论固化成可复现算法，**不再假设 faceId 等于 raceId**。依据全部来自
官方 Flash 客户端（`cache/play/...`，证据与原文引用见
`docs/research/2026-10-29-本体皮肤faceId与新品顺序.md`）：

1. `mmo.interfaces.pet.peticon.PetIconContainer.calcAvailableFaceId`（L131–142）
   —— `faceId >= 10000` 且不在 `PetIconConfig.AVAILABLE_FACEID_AFTER10000`（20 项白名单）里时取
   `faceId % 10000`；否则原样。
2. `PetIconContainer.calcChangePetSkinFaceId`（L144–177）—— 依次早退：
   ① `(faceId+"")` 长度 > 4 → 原样；② `sign` 含「双形态」→ 原样；
   ③ `iconInfo` 为空或不含 `#` → 原样；④ `sign` 不含「皮肤」→ 原样；
   ⑤ 皮肤组为空 → 原样；⑥ 否则取**组内 raceId 最大的成员**
   （`Cpsv3Skin.raceId`，经 `ChangePetSkinService.getLatestRaceIdByRaceId`）。
3. `PetIconTinyConfig.isTinyIconAvailible`（用**取模后**的 faceId 判定）+ `_url` 用**改写后**的
   showFaceId：`peticon/split/tinypeticon<showFaceId>` 或 `peticon/peticon<showFaceId>`。
4. 资源 URL 的版本段：`VersManager.getVersion` 先查 `versiondata` 登记版本，**查不到就回落
   `DEFAULT_VERSION = "2000"`**（L184–202）——所以「清单里没有」不等于「官方没有资源」。
5. 皮肤组来自客户端内置表 `mmo.changepetskinv3.other.Cpsv3SkinConfig.SKIN_DEFINES` /
   `SKIN_GROUPS`（不是服务器下发，也不等于图鉴的 `groupRaceId`）。版本必须取 `versiondata`
   当前版本（2026-10-29 为 `2026102266221477`，697 组；缓存里的旧版 693 组会算错 8 只）。

不确定性口径（都写进返回值的 `face_id_source` / `notes`，不静默）：
- 白名单 id（≥10000 且不取模）的图有时在主库、有时在 split 且用原始 id；
- 图鉴里没有的 raceId、皮肤表里没有的皮肤，一律**原样用自己的 id**（与客户端一致），不猜。
"""
import re
import struct

SPECIAL_RES_FLAG = 10000
DEFAULT_VERSION = "2000"
SKIN_SERVICE_PATH = "changepetskinv3/changepetskinservice"

#: 映射依据的出处（写进 manifest，供复核）
SOURCE = {
    "container": "mmo.interfaces.pet.peticon.PetIconContainer"
                 "（calcAvailableFaceId L131-142、calcChangePetSkinFaceId L144-177）",
    "tiny": "mmo.interfaces.pet.peticon.PetIconTinyConfig.isTinyIconAvailible"
            "（RACE_ID_SET 或 RACE_ID_SINCE_ALWAYS_AVAILIBLE=2665）",
    "version": "mmo.loader.scheduler.VersManager.getVersion（查不到登记版本回落 DEFAULT_VERSION=2000）",
    "skin_table": "mmo.changepetskinv3.other.Cpsv3SkinConfig.SKIN_DEFINES / SKIN_GROUPS"
                  "（客户端内置；组内最大 raceId = Cpsv3Skin.raceId）",
    "dictionary": "mmo.interfaces.pet.data.PetDictionaryDataItem"
                  "（sign 的「皮肤」「双形态」、iconInfo 的「含 #」开关）",
    "note": "以上均为 t1 反编译原文，2026-10-29；证据文档 "
            "docs/research/2026-10-29-本体皮肤faceId与新品顺序.md",
}

#: face_id_source 取值的中文说明（写进 manifest 与报告，避免只有代号）
FACE_ID_SOURCE_TEXT = {
    "identity": "本体/非皮肤：faceId 就是自己的 raceId",
    "identity_over_4_digits": "faceId 是 5 位以上（白名单 id），客户端不改写",
    "identity_multiple_form": "sign 含「双形态」，客户端不改写",
    "identity_no_icon_info": "图鉴 iconInfo 为空或不含 #，客户端不改写",
    "identity_no_group": "客户端皮肤表里没有这只的组，getGroupAllSkinIdByOne 返回空，不改写",
    "skin_group": "皮肤：取客户端皮肤表组内 raceId 最大的成员（Cpsv3Skin.raceId）",
    "alias_mod_10000": "faceId ≥ 10000 且不在白名单，客户端取 %% %d 后再算" % SPECIAL_RES_FLAG,
    "raw_race_id_fallback": "取模后的 id 没有资源，回退原始 raceId 的资源（我方补救口径，非客户端行为）",
}

_SKIN_TAG = "皮肤"
_MULTIFORM_TAG = "双形态"


class FaceMapError(Exception):
    """faceId 映射失败；消息一律中文。"""


# ------------------------------------------------------------------ 客户端内置皮肤表


def _as_list(value):
    return value if isinstance(value, list) else []


def _member_of(item):
    """把 `availablePets` 一条规整成 `{race_id, base_race_id}`；不合格返回 None。"""
    if not isinstance(item, dict):
        return None
    try:
        race_id = int(item.get("raceId"))
    except (TypeError, ValueError):
        return None
    try:
        base = int(item.get("raceIdNeed"))
    except (TypeError, ValueError):
        base = 0
    return {"race_id": race_id, "base_race_id": base}


class SkinIndex:
    """客户端皮肤表索引：raceId → 组；组内「最新」= raceId 最大的成员。"""

    def __init__(self, defines, groups=None, version=None):
        self.defines = list(defines or [])
        self.groups = [list(g) if isinstance(g, list) else [] for g in (groups or [])]
        self.version = version
        self._groups = []
        self._by_race = {}
        for define in self.defines:
            if not isinstance(define, dict):
                continue
            members = [m for m in (_member_of(p) for p in _as_list(define.get("availablePets"))) if m]
            if not members:
                continue
            group = {
                "id": define.get("id"),
                "name": define.get("name"),
                "show": bool(define.get("show", True)),
                "members": sorted(members, key=lambda m: m["race_id"]),
                "show_face_id": max(m["race_id"] for m in members),
            }
            self._groups.append(group)
            for member in members:
                # 客户端 `Cpsv3Skin.valueOfRaceId` 也是后者覆盖前者（同一 raceId 只属一个组）
                self._by_race[member["race_id"]] = group

    def __len__(self):
        return len(self._groups)

    def group_of(self, race_id):
        return self._by_race.get(int(race_id)) if race_id is not None else None

    def members_of(self, race_id):
        group = self.group_of(race_id)
        return list(group["members"]) if group else []

    def show_face_id(self, race_id):
        """组内最大 raceId；不在表里返回 None（调用方按客户端原样处理）。"""
        group = self.group_of(race_id)
        return group["show_face_id"] if group else None

    def summary(self):
        return {"groups": len(self._groups), "races": len(self._by_race),
                "version": self.version}


def load_skin_index(swf_bytes, version=None):
    """从 `changepetskinservice` SWF 的 ABC 静态初始化里读两张表。

    用 `aoqi_client.avm.evaluate_cinit`（与 `aoqi_client.forms.load_form_conf` 同一套路），
    **不需要 FFDec**：数组/对象字面量都在常量池里。
    """
    from aoqi_client.abc import AbcFile
    from aoqi_client.avm import evaluate_cinit
    from aoqi_client.swf import abc_blocks

    for data in abc_blocks(swf_bytes):
        try:
            abc = AbcFile(data)
        except Exception:                     # noqa: BLE001  ABC 坏块不影响后续块
            continue
        for instance, cls in zip(abc.instances, abc.classes):
            if abc.name(instance["name"]) != "Cpsv3SkinConfig":
                continue
            values = evaluate_cinit(abc, cls["cinit"])
            defines = _as_list(values.get("SKIN_DEFINES_SRC"))
            if not defines:
                continue
            index = SkinIndex(defines, _as_list(values.get("SKIN_GROUPS_SRC")), version=version)
            return index
    raise FaceMapError("皮肤表解析失败：changepetskinv3/changepetskinservice 里没有 "
                       "Cpsv3SkinConfig.SKIN_DEFINES（版本 %s）" % (version or "未知"))


def load_skin_index_from_cache(cache_dir, manifest, prefer_version=None, loader=None):
    """从本地缓存 / 清单版本读皮肤表；返回 `(SkinIndex, meta)`。

    `loader` 注入下载函数（`loader(url) -> bytes`）时，缓存里没有清单版本会去下载。
    找不到就抛 `FaceMapError`（中文，带路径与版本）。
    """
    import glob
    import os

    pattern = os.path.join(cache_dir, "play", *SKIN_SERVICE_PATH.split("/")) + "~*.swf"
    candidates = sorted(glob.glob(pattern))
    version = prefer_version
    if not version:
        match = re.search(r"~(\d+)\.swf$", candidates[-1]) if candidates else None
        version = match.group(1) if match else None
    target = None
    for path in candidates:
        if version and path.endswith("~%s.swf" % version):
            target = path
            break
    if target is None and loader is not None and version:
        url = "https://aoqi.100bt.com/play/%s~%s.swf" % (SKIN_SERVICE_PATH, version)
        from_tmp = os.path.join(cache_dir, "play", *SKIN_SERVICE_PATH.split("/")) + "~%s.swf" % version
        os.makedirs(os.path.dirname(from_tmp), exist_ok=True)
        data = loader(url)
        with open(from_tmp, "wb") as stream:
            stream.write(data)
        target = from_tmp
    if target is None:
        if candidates:
            target = candidates[-1]
            version = (re.search(r"~(\d+)\.swf$", target) or [None]).group(1) \
                if re.search(r"~(\d+)\.swf$", target) else version
        else:
            raise FaceMapError("本地缓存没有 %s；请先运行 python client_main.py 拉取官方资源"
                               % SKIN_SERVICE_PATH)
    with open(target, "rb") as stream:
        data = stream.read()
    index = load_skin_index(data, version=version)
    declared = (manifest or {}).get(SKIN_SERVICE_PATH)
    meta = {"path": SKIN_SERVICE_PATH, "version": version, "declared_version": declared,
            "cache_file": os.path.basename(target), "groups": len(index),
            "stale": bool(declared and version and str(declared) != str(version))}
    return index, meta


# ------------------------------------------------------------------ 图鉴字段判定


def _sign_tags(item):
    sign = (item or {}).get("sign") or ""
    return [part.strip() for part in sign.split(",") if part.strip()]


def is_skin(item):
    """`PetDictionaryDataItem.isSkin()`：sign 里有「皮肤」。"""
    return _SKIN_TAG in _sign_tags(item)


def is_multiple_form(item):
    """`PetDictionaryDataItem.isMultipleForm()`：sign 里有「双形态」。"""
    return _MULTIFORM_TAG in _sign_tags(item)


def icon_info_has_marker(item):
    """`iconInfo` 含 `#`（`PetMarkIcon` 的「底框帧#角标帧」；客户端只当开关用）。"""
    info = (item or {}).get("iconInfo") or ""
    return bool(info) and "#" in info


# ------------------------------------------------------------------ 三段算法


def available_face_id(race_id, whitelist=None):
    """`PetIconContainer.calcAvailableFaceId`：返回 `(face_id, source)`。"""
    race_id = int(race_id)
    white = {int(x) for x in (whitelist or ())}
    if race_id >= SPECIAL_RES_FLAG and race_id not in white:
        return race_id % SPECIAL_RES_FLAG, "alias_mod_10000"
    if race_id >= SPECIAL_RES_FLAG:
        return race_id, "identity"
    return race_id, "identity"


def skin_face_id(face_id, item, skin_index):
    """`PetIconContainer.calcChangePetSkinFaceId`：返回 `(show_face_id, source, group_id)`。"""
    if len(str(face_id)) > 4:
        return face_id, "identity_over_4_digits", None
    if not item:
        return face_id, "identity", None            # 图鉴查不到 → 原样
    if is_multiple_form(item):
        return face_id, "identity_multiple_form", None
    if not icon_info_has_marker(item):
        return face_id, "identity_no_icon_info", None
    if not is_skin(item):
        return face_id, "identity", None
    group = skin_index.group_of(face_id) if skin_index is not None else None
    if not group:
        return face_id, "identity_no_group", None
    return group["show_face_id"], "skin_group", group["id"]


def is_tiny_available(face_id, tiny_ids=None, tiny_since=None):
    """`PetIconTinyConfig.isTinyIconAvailible`：命中 RACE_ID_SET 或 faceId ≥ 常数。"""
    if face_id is None:
        return False
    if tiny_ids and int(face_id) in tiny_ids:
        return True
    return tiny_since is not None and int(face_id) >= int(tiny_since)


def icon_resource(race_id, dictionary, skin_index=None, whitelist=None, tiny_ids=None,
                  tiny_since=None):
    """完整三段：raceId → faceId → showFaceId → peticon 资源路径。

    返回 dict：
    - `face_id`：取模后的 faceId（决定 tiny 判定）
    - `show_face_id`：客户端实际拼进 URL 的 id
    - `tiny` / `resource`：`peticon/split/tinypeticon<show>` 或 `peticon/peticon<show>`
    - `face_id_source`：哪一条规则生效（见 `FACE_ID_SOURCE_TEXT`）
    - `group_id`：命中的客户端皮肤组（没有则 None）
    - `raw_resource`：原始 raceId 的资源路径（仅当发生过 `% 10000`，供回退探测用）
    """
    race_id = int(race_id)
    item = (dictionary or {}).get(str(race_id)) or None
    face_id, face_source = available_face_id(race_id, whitelist)
    show_face_id, skin_source, group_id = skin_face_id(face_id, item, skin_index)
    if skin_source != "identity" or face_source != "identity":
        source = skin_source if skin_source != "identity" else face_source
    else:
        source = "identity"
    tiny = is_tiny_available(face_id, tiny_ids, tiny_since)
    resource = avatar_resource_path(show_face_id, tiny)
    raw_resource = None
    if face_id != race_id:
        raw_tiny = is_tiny_available(race_id, tiny_ids, tiny_since)
        raw_resource = avatar_resource_path(race_id, raw_tiny)
    return {"race_id": race_id, "face_id": face_id, "show_face_id": show_face_id,
            "tiny": tiny, "resource": resource, "raw_resource": raw_resource,
            "face_id_source": source, "group_id": group_id,
            "available_source": face_source, "skin_source": skin_source}


def avatar_resource_path(icon_id, tiny):
    """资源路径：有 split 小图库用 `peticon/split/tinypeticon<id>`，否则主库 `peticon/peticon<id>`。"""
    template = "peticon/split/tinypeticon%d" if tiny else "peticon/peticon%d"
    return template % int(icon_id)


def resource_icon_id(resource):
    """`peticon/split/tinypeticon7534` → 7534（资源里的符号类名用的是这个 id）。"""
    match = re.search(r"(\d+)$", resource or "")
    if not match:
        raise FaceMapError("资源路径里没有数字 id：%r" % (resource,))
    return int(match.group(1))


# ------------------------------------------------------------------ 候选 → 映射表


def map_candidates(candidates, dictionary, skin_index=None, whitelist=None,
                   tiny_ids=None, tiny_since=None):
    """把 `fetch_peticon.collect_candidates` 的候选表逐个算成映射行。

    `candidates`: `{raceId: {"era", "name", "role", "base"}}`（既有结构）。
    返回按 raceId 升序的行；同一份资源被多只共用时靠 `resource` 分组，不在这里合并。
    """
    rows = []
    for race_id in sorted(int(key) for key in (candidates or {})):
        info = candidates[race_id] if race_id in candidates else candidates[str(race_id)]
        item = (dictionary or {}).get(str(race_id)) or {}
        mapped = icon_resource(race_id, dictionary, skin_index, whitelist, tiny_ids, tiny_since)
        rows.append({
            "race_id": race_id,
            "name": info.get("name") or item.get("orgName") or "",
            "era": info.get("era"),
            "role": info.get("role"),
            "base_race_id": info.get("base"),
            "dictionary_id": item.get("dictionaryId"),
            "online_date": (item.get("onlineDate") or ""),
            "group_id": mapped["group_id"],
            "face_id": mapped["face_id"],
            "show_face_id": mapped["show_face_id"],
            "tiny": mapped["tiny"],
            "resource": mapped["resource"],
            "raw_resource": mapped["raw_resource"],
            "face_id_source": mapped["face_id_source"],
            "available_source": mapped["available_source"],
            "skin_source": mapped["skin_source"],
        })
    return rows


def group_rows_by_resource(rows):
    """按资源路径分组：一份 PNG 对应一个资源，`race_ids` 是「看到这张图的全部 raceId」。"""
    groups = {}
    for row in rows:
        entry = groups.get(row["resource"])
        if entry is None:
            groups[row["resource"]] = {
                "resource": row["resource"],
                "icon_id": resource_icon_id(row["resource"]),
                "show_face_id": row["show_face_id"],
                "races": [dict(row)],
            }
        else:
            entry["races"].append(dict(row))
    return [groups[key] for key in sorted(groups, key=lambda item: resource_icon_id(item))]


def face_id_report(rows):
    """按 face_id_source 汇总（报告用，避免只报一个笼统覆盖率）。"""
    counts = {}
    for row in rows:
        counts[row["face_id_source"]] = counts.get(row["face_id_source"], 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def lookup(rows, race_id):
    """在映射行里按 raceId 取一条（报告/自检用）。"""
    race_id = int(race_id)
    for row in rows:
        if row["race_id"] == race_id:
            return row
    return None


# ------------------------------------------------------------------ 打包/解包 SWF 字节（自检用）


def build_symbol_class_swf(entries, sprite_id, frames=1):
    """造一份带 `SymbolClass` 的最小 SWF：`{类名后缀: 字符id}` → 字节。

    只给测试用（写死 FWS / 无压缩），保证自检不依赖 FFDec。
    """
    payload = bytearray()
    payload += struct.pack("<H", len(entries))
    for suffix, char_id in entries:
        payload += struct.pack("<H", char_id)
        payload += suffix.encode("utf-8") + b"\x00"
    body = bytes([0x00]) + b"\x00\x0c" + b"\x00\x01"
    body += struct.pack("<H", (76 << 6) | 0x3F) + struct.pack("<I", len(payload)) + bytes(payload)
    sprite = struct.pack("<HH", sprite_id, frames) + b"\x00\x00"
    body += struct.pack("<H", (39 << 6) | len(sprite)) + sprite
    body += b"\x00\x00"
    return b"FWS" + bytes([9]) + struct.pack("<I", 8 + len(body)) + body


def _swf_payloads(data):
    """按 SWF 标签切分（支持 FWS/CWS）；返回 [(标签码, 负载)]。"""
    if not data:
        return []
    head = data[:3]
    body = data
    if head == b"CWS":
        import zlib
        try:
            body = zlib.decompress(data[8:])
        except zlib.error:
            return []
    elif head != b"FWS":
        return []
    if len(body) < 8:
        return []
    nbits = body[0] >> 3
    pos = (5 + 4 * nbits + 7) // 8 + 4
    out = []
    while pos + 2 <= len(body):
        code_and_len = struct.unpack_from("<H", body, pos)[0]
        pos += 2
        code = code_and_len >> 6
        length = code_and_len & 0x3F
        if length == 0x3F:
            if pos + 4 > len(body):
                break
            length = struct.unpack_from("<I", body, pos)[0]
            pos += 4
        out.append((code, body[pos:pos + length]))
        pos += length
        if code == 0:
            break
    return out


#: `SymbolClass`（76）优先、`ExportAssets`（56）兜底：两者都是「字符 id + 类名」的平表
CLASS_TAGS = (76, 56)


def symbol_classes(data):
    """从 SWF 字节直接读 `{字符id: 类名}`（不调 FFDec，省一次 JVM 启动）。"""
    classes = {}
    for code, payload in _swf_payloads(data):
        if code not in CLASS_TAGS or len(payload) < 2:
            continue
        count = struct.unpack_from("<H", payload, 0)[0]
        pos = 2
        for _ in range(count):
            if pos + 2 > len(payload):
                break
            char_id = struct.unpack_from("<H", payload, pos)[0]
            pos += 2
            end = payload.find(b"\x00", pos)
            if end < 0:
                break
            classes.setdefault(char_id, payload[pos:end].decode("utf-8", "replace"))
            pos = end + 1
    return classes
