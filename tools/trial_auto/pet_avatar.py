"""精灵头像（peticon）↔ 本体（raceId）一一对应目录与带角标遮罩的图像匹配器。

用于 `tools/trial_auto/auto_select.py` 在游戏中自动识别阵型/弹窗面板上的：
- 左侧宿主列表（`spLeading`，如契约兽宿主 / 元能师 / 幻元技施法者）
- 右侧契约兽网格（`SelectSummon` `spCell_0..11`）
- 元能技阵型盘目标精灵（`SelectTransform` `spForm` ROI 多尺度搜索）
- 幻元技属性按钮图标（`SelectSelfTransform` `btnAttribute_0..11` ↔ `web/assets/official/attr/*.png`）

核心设计原则：
1. **复用官方表**：通过 `aoqi_client.formation_code.race_info`、`tools.avatar_face_map.load_skin_index_from_cache`、
   `aoqi_sim.transform` 与 `web/assets/official/manifest.json` 建立头像 `face_id` → 皮肤 `race_id` →Canonical 本体 `base_race_id`
   的权威映射，避免手写重名表或重复解析 SWF。
2. **四角遮罩 NCC 匹配**：游戏面板头像四角会叠加属性徽章、阶位角标、试用标识与契约标记（`layerIcons`）。
   对模板与待测区域裁去外框与四角三角形后，再用 `cv2.TM_CCOEFF_NORMED` 进行 `±search_radius` 平移搜索，
   对微调缩放/偏移和亮度变化鲁棒；对仅换肤的同本体精灵也会逐一尝试其家族及关联皮肤头像。
"""
from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np
from PIL import Image

from aoqi_client import resources
from aoqi_client.extract import create_param_names, extract_pets
from aoqi_client.formation_code import GAME_LINK_CARRY, decode as decode_formation_code, race_info
from aoqi_sim.jobs import hero_grantor
from aoqi_sim.transform import (
    ELEMENT_SKILL,
    ENERGIZE_SKILL,
    SELF_ELEMENT_SKILL,
    element_skill_of,
    extract_transform_skills,
    self_element_attribute,
    self_element_skill_ids,
    self_element_skill_of,
)
from tools.avatar_face_map import SkinIndex, load_skin_index_from_cache


_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_ASSETS_ROOT = _REPO_ROOT / "web" / "assets" / "official"
_DEFAULT_MANIFEST = _DEFAULT_ASSETS_ROOT / "manifest.json"
_DEFAULT_ATTR_DIR = _DEFAULT_ASSETS_ROOT / "attr"
_DEFAULT_CACHE_DIR = _REPO_ROOT / "cache"

ATTRIBUTE_NAMES: Dict[int, str] = {
    21: "神草",
    22: "神水",
    23: "神火",
    24: "神暗",
    25: "神光",
    26: "神灵",
    27: "神无极",
    28: "神幻",
}

_ATTR_ALIASES: Dict[str, str] = {
    "草": "神草",
    "水": "神水",
    "火": "神火",
    "暗": "神暗",
    "光": "神光",
    "灵": "神灵",
    "无极": "神无极",
    "幻": "神幻",
}
for _aid, _aname in ATTRIBUTE_NAMES.items():
    _ATTR_ALIASES[_aname] = _aname
    _ATTR_ALIASES[str(_aid)] = _aname

_DEFAULT_CATALOG_CACHE: Dict[Tuple[str, str], "PetAvatarCatalog"] = {}
_TEMPLATE_CACHE: Dict[Tuple[str, int], Tuple[np.ndarray, Optional[np.ndarray]]] = {}


class PetAvatarError(RuntimeError):
    """精灵目录解析、阵型代码解码或头像匹配失败时抛出。"""


def normalize_attribute_name(value: Any) -> str:
    """将官方属性编号或简称（如 21 / '神草' / '草'）规范化为正式属性名。"""
    if isinstance(value, int) and not isinstance(value, bool):
        name = ATTRIBUTE_NAMES.get(value)
        if name is None:
            raise PetAvatarError("未知属性编号：%r（有效范围 %s）" % (value, sorted(ATTRIBUTE_NAMES)))
        return name
    text = str(value or "").strip()
    if text in _ATTR_ALIASES:
        return _ATTR_ALIASES[text]
    raise PetAvatarError("未知属性名：%r（可选：%s）" % (value, "、".join(ATTRIBUTE_NAMES.values())))


def _strip_era_prefix(name: str) -> str:
    """去掉 `[神运]` / `[星迹]` 等时代前缀，供后缀查重用。"""
    text = name.strip()
    if text.startswith("[") and "]" in text:
        return text.split("]", 1)[1].strip()
    return text


def _read_bgr_and_alpha(path: Path) -> Tuple[np.ndarray, np.ndarray]:
    """以 BGR 顺序读取图片并返回 `(bgr, alpha)`（支持 Windows 中文路径与透明前景）。"""
    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        arr = np.asarray(rgba, dtype=np.uint8)
    # 与游戏 UI 深色底/Alpha 裁切一致：保留 RGB 前景，透明区置 0 不干扰 mask 内的有效像素
    rgb = arr[:, :, :3].copy()
    alpha = arr[:, :, 3].copy()
    if np.any(alpha == 0):
        rgb[alpha < 16] = 0
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), alpha


def _read_bgr(path: Path) -> np.ndarray:
    """以 RGB→BGR 顺序读取图片文件（支持 Windows 中文路径与 RGBA 白/透明混成）。"""
    return _read_bgr_and_alpha(path)[0]


@lru_cache(maxsize=64)
def build_corner_mask(
    icon_size: int = 60,
    border: int = 2,
    corner_cut_ratio: float = 0.31,
    mask_tr_badge: bool = False,
) -> np.ndarray:
    """构造带外框裁剪、四角三角形（及可选右上角“灵/洄/忆”徽章）遮罩的 3 通道 uint8 mask。"""
    size = int(icon_size)
    mask = np.full((size, size), 255, dtype=np.uint8)
    if border > 0 and border * 2 < size:
        mask[:border, :] = 0
        mask[-border:, :] = 0
        mask[:, :border] = 0
        mask[:, -border:] = 0
    cut = max(0, int(round(size * float(corner_cut_ratio))))
    if cut > 0:
        yy, xx = np.ogrid[:size, :size]
        tl = (yy + xx) < cut
        tr = (yy + (size - 1 - xx)) < cut
        bl = ((size - 1 - yy) + xx) < cut
        br = ((size - 1 - yy) + (size - 1 - xx)) < cut
        mask[tl | tr | bl | br] = 0
    if mask_tr_badge:
        # 契约弹窗/列表头像右上角常叠加圆形“灵/洄/忆”角标，遮掉右上区域避免误伤匹配度
        mask[:max(1, int(round(size * 0.44))), min(size - 1, int(round(size * 0.54))):] = 0
    return np.repeat(mask[:, :, None], 3, axis=2)


def _load_cached_template_pair(path: Path, icon_size: int = 60) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """读取并缓存 `(bgr, alpha_fg_mask)`；仅当图像确实含透明背景时保留 `alpha_fg_mask`。"""
    size = int(icon_size)
    key = (str(path), size)
    cached = _TEMPLATE_CACHE.get(key)
    if cached is not None:
        return cached
    bgr, alpha = _read_bgr_and_alpha(path)
    if bgr.shape[0] != size or bgr.shape[1] != size:
        interp = cv2.INTER_AREA if bgr.shape[0] >= size else cv2.INTER_LINEAR
        bgr = cv2.resize(bgr, (size, size), interpolation=interp)
        alpha = cv2.resize(alpha, (size, size), interpolation=interp)
    fg_bool = alpha >= 128
    alpha_mask: Optional[np.ndarray] = None
    if np.any(~fg_bool) and float(fg_bool.mean()) >= 0.25:
        alpha_mask = fg_bool
    pair = (bgr, alpha_mask)
    _TEMPLATE_CACHE[key] = pair
    return pair


def load_avatar_template(path: Path, icon_size: int = 60) -> np.ndarray:
    """加载并缓存缩放到 `icon_size x icon_size` 的 BGR 精灵头像模板。"""
    return _load_cached_template_pair(path, icon_size)[0]


def load_avatar_mask(
    path: Path,
    icon_size: int = 60,
    border: int = 2,
    corner_cut_ratio: float = 0.31,
    mask_tr_badge: bool = False,
) -> np.ndarray:
    """结合四角角标遮罩与模板自身透明通道生成精确 3 通道 uint8 匹配遮罩。"""
    base = build_corner_mask(
        icon_size,
        border=border,
        corner_cut_ratio=corner_cut_ratio,
        mask_tr_badge=mask_tr_badge,
    )
    _, alpha_fg = _load_cached_template_pair(path, icon_size)
    if alpha_fg is None:
        return base
    combined = (base[:, :, 0] > 0) & alpha_fg
    if float(combined.mean()) < 0.20:
        return base
    return np.repeat((combined.astype(np.uint8) * 255)[:, :, None], 3, axis=2)


def _to_bgr_frame(frame: np.ndarray) -> np.ndarray:
    """将 RGB 或 BGR 帧统一为 3 通道 BGR uint8；约定输入像素矩阵与 `ui_trial` 同为 RGB。"""
    arr = np.asarray(frame, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("图像帧形状无效：%r" % (arr.shape,))
    return cv2.cvtColor(arr[:, :, :3], cv2.COLOR_RGB2BGR)


def _safe_match_map(patch: np.ndarray, tmpl: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """运行掩码版 TM_CCOEFF_NORMED，把平坦纯色背景导致的 NaN/Inf/越界值置为 -1。"""
    res = cv2.matchTemplate(patch, tmpl, cv2.TM_CCOEFF_NORMED, mask=mask)
    return np.where(np.isfinite(res) & (res <= 1.01) & (res >= -1.01), res, -1.0)


class PetAvatarCatalog:
    """精灵本体 ↔ 皮肤 ↔ peticon 头像的一一对应目录及自动选技解码器。"""

    def __init__(
        self,
        pets: Dict[Any, Dict[str, Any]],
        manifest: Optional[Dict[str, Any]] = None,
        skin_index: Optional[SkinIndex] = None,
        icon_root: Optional[Path] = None,
        attr_dir: Optional[Path] = None,
        transform_skills: Optional[Dict[int, Dict[str, Any]]] = None,
    ):
        # aoqi_sim.transform 需要按 str(raceId)/int(raceId) 索引的原始图鉴表
        self.dictionary: Dict[str, Dict[str, Any]] = {}
        for k, v in (pets or {}).items():
            if isinstance(v, dict):
                rid = v.get("raceId") or v.get("id") or k
                rec = v if v.get("orgName") or not v.get("name") else {**v, "orgName": v["name"]}
                self.dictionary[str(rid)] = rec
        self.race_info: Dict[int, Dict[str, Any]] = race_info(self.dictionary) if self.dictionary else {}
        self.skin_index = skin_index
        self.icon_root = Path(icon_root) if icon_root is not None else _DEFAULT_ASSETS_ROOT
        self.attr_dir = Path(attr_dir) if attr_dir is not None else _DEFAULT_ATTR_DIR
        self.transform_skills: Dict[int, Dict[str, Any]] = dict(transform_skills or {})

        # 本体 <-> 同本体全部 raceId（含专用皮肤）
        self.base_to_races: Dict[int, List[int]] = {}
        for rid, info in self.race_info.items():
            base = int(info.get("base") or rid)
            self.base_to_races.setdefault(base, []).append(rid)
        for base, rids in self.base_to_races.items():
            rids.sort(key=lambda r: (0 if r == base else 1, r))

        # face_id <-> PNG 路径，以及 race_id -> face_id / face_id -> canonical race_id
        self.icon_paths: Dict[int, Path] = {}
        self.face_by_race: Dict[int, int] = {}
        self.races_by_face: Dict[int, List[int]] = {}

        peticon_dir = self.icon_root / "peticon"
        if peticon_dir.is_dir():
            for png in peticon_dir.glob("*.png"):
                if png.stem.isdigit():
                    fid = int(png.stem)
                    self.icon_paths[fid] = png
                    self.face_by_race.setdefault(fid, fid)
                    self.races_by_face.setdefault(fid, [])
                    if fid not in self.races_by_face[fid]:
                        self.races_by_face[fid].append(fid)

        pi = (manifest or {}).get("peticon") if isinstance(manifest, dict) else None
        if isinstance(pi, dict):
            idx = pi.get("index") if isinstance(pi.get("index"), dict) else {}
            for r_key, rel in idx.items():
                if not str(r_key).isdigit():
                    continue
                rid = int(r_key)
                candidate = self.icon_root / str(rel)
                stem = Path(str(rel)).stem
                if not stem.isdigit() or not candidate.is_file():
                    continue
                fid = int(stem)
                self.icon_paths[fid] = candidate
                self.face_by_race[rid] = fid
                self.races_by_face.setdefault(fid, [])
                if rid not in self.races_by_face[fid]:
                    self.races_by_face[fid].append(rid)

            files_meta = pi.get("files") if isinstance(pi.get("files"), dict) else {}
            for fid_key, entry in files_meta.items():
                if not isinstance(entry, dict):
                    continue
                rel = entry.get("rel")
                if not rel:
                    continue
                candidate = self.icon_root / str(rel)
                if not str(fid_key).isdigit() or not candidate.is_file():
                    continue
                fid = int(fid_key)
                self.icon_paths.setdefault(fid, candidate)
                for r_entry in entry.get("race_ids") or []:
                    if isinstance(r_entry, int):
                        self.face_by_race.setdefault(r_entry, fid)
                        self.races_by_face.setdefault(fid, [])
                        if r_entry not in self.races_by_face[fid]:
                            self.races_by_face[fid].append(r_entry)

        # 确保没有 manifest 时图鉴里的 faceId 也能对上 peticon/{faceId}.png
        for k, entry in self.dictionary.items():
            rid = int(k) if str(k).isdigit() else None
            fid = entry.get("faceId") or entry.get("raceId") or rid
            if rid is None or not isinstance(fid, int):
                continue
            if fid in self.icon_paths:
                self.face_by_race.setdefault(rid, fid)
                self.races_by_face.setdefault(fid, [])
                if rid not in self.races_by_face[fid]:
                    self.races_by_face[fid].append(rid)

        # 建立唯一 canonical race -> face_id / face_id -> canonical base 索引
        self.base_by_face: Dict[int, int] = {}
        for fid, rids in self.races_by_face.items():
            # 优先取与 fid 同号且在图鉴的记录，再回退到关联的最小 raceId 的本体
            primary = fid if fid in self.race_info else (rids[0] if rids else fid)
            self.base_by_face[fid] = self.base_race_of(primary)

        # 名称查表（仅存有效 race_id；解析时再按 base_race_of 归一到本体）
        self._by_exact_name: Dict[str, List[int]] = {}
        self._by_short_name: Dict[str, List[int]] = {}
        for rid, info in sorted(self.race_info.items()):
            name = str(info.get("name") or "").strip()
            if not name:
                continue
            self._by_exact_name.setdefault(name, []).append(rid)
            short = _strip_era_prefix(name)
            self._by_short_name.setdefault(short, []).append(rid)
            if "·" in short:
                suffix = short.split("·")[-1].strip()
                if suffix:
                    self._by_short_name.setdefault(suffix, []).append(rid)
        self._matrix_cache: Dict[Tuple[int, int, float, bool], Tuple[List[int], np.ndarray]] = {}

    @classmethod
    def load_default(
        cls,
        project_root: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
    ) -> "PetAvatarCatalog":
        """从本地离线缓存 SWF 与官方 `peticon` 资源目录加载并缓存默认目录。"""
        root = Path(project_root) if project_root is not None else _REPO_ROOT
        cdir = Path(cache_dir) if cache_dir is not None else (root / "cache")
        key = (str(root.resolve()), str(cdir.resolve()))
        cached = _DEFAULT_CATALOG_CACHE.get(key)
        if cached is not None:
            return cached

        res = resources.offline_fetch(
            str(cdir),
            keys=["interfaces", "petdictionarydata", "petdictionarydataupdate", "formationservice"],
            log=lambda *_: None,
        )
        names = create_param_names(res.files["interfaces"])
        pets = extract_pets(res.files["petdictionarydata"], names)
        if "petdictionarydataupdate" in res.files:
            pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
        transform_skills = extract_transform_skills(res.files["formationservice"])

        assets_root = root / "web" / "assets" / "official"
        manifest_path = assets_root / "manifest.json"
        manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.is_file() else {}
        skin_idx: Optional[SkinIndex] = None
        if manifest:
            try:
                skin_idx, _ = load_skin_index_from_cache(cdir, manifest)
            except Exception:
                skin_idx = None

        catalog = cls(
            pets=pets,
            manifest=manifest,
            skin_index=skin_idx,
            icon_root=assets_root,
            attr_dir=assets_root / "attr",
            transform_skills=transform_skills,
        )
        _DEFAULT_CATALOG_CACHE[key] = catalog
        return catalog

    # ------------------------------------------------------------ 映射与查找
    def base_race_of(self, race_id: int) -> int:
        rid = int(race_id)
        info = self.race_info.get(rid)
        if info and info.get("base"):
            return int(info["base"])
        return rid

    def name_of(self, race_id: int) -> str:
        rid = int(race_id)
        info = self.race_info.get(rid)
        if info and info.get("name"):
            return str(info["name"])
        return "精灵 %d" % rid

    def canonical_name(self, race_id: int) -> str:
        return self.name_of(self.base_race_of(race_id))

    def family_races(self, race_id: int) -> List[int]:
        base = self.base_race_of(race_id)
        return list(self.base_to_races.get(base) or [base])

    def skin_group_races(self, race_id: int) -> List[int]:
        if self.skin_index is None:
            return []
        out: List[int] = []
        seen = set()
        for member in self.family_races(race_id):
            for entry in self.skin_index.members_of(member) or []:
                mrid = entry.get("race_id")
                if isinstance(mrid, int) and mrid not in seen:
                    seen.add(mrid)
                    out.append(mrid)
        return out

    def face_id_for(self, race_id: int) -> Optional[int]:
        rid = int(race_id)
        fid = self.face_by_race.get(rid)
        if fid is not None and fid in self.icon_paths:
            return fid
        if rid in self.icon_paths:
            return rid
        return None

    def avatar_fids_for(self, race_id: int, include_skin_group: bool = True) -> List[int]:
        """返回某一精灵（含指定形态、同本体全部皮肤、以及可选跨代共享皮肤）可用的头像 `face_id` 列表。"""
        rid = int(race_id)
        base = self.base_race_of(rid)
        ordered_races: List[int] = [rid]
        if base != rid:
            ordered_races.append(base)
        ordered_races.extend(self.family_races(base))
        if include_skin_group:
            ordered_races.extend(self.skin_group_races(base))

        out: List[int] = []
        seen = set()
        for cand in ordered_races:
            fid = self.face_id_for(cand)
            if fid is not None and fid not in seen:
                seen.add(fid)
                out.append(fid)
        return out

    def resolve_face_to_base(self, face_id: int) -> Optional[int]:
        fid = int(face_id)
        if fid in self.base_by_face:
            return self.base_by_face[fid]
        if fid in self.race_info:
            return self.base_race_of(fid)
        return None

    def resolve_pet(self, query: Any) -> int:
        """把精灵 ID / 皮肤名 / 本体名 / 唯一去前缀名解析为本体 `base_race_id`。"""
        if isinstance(query, int) and not isinstance(query, bool):
            if query in self.race_info or query in self.icon_paths or query in self.base_by_face:
                return self.base_race_of(query) if query in self.race_info else self.base_by_face.get(query, query)
            raise PetAvatarError("图鉴与头像库中找不到精灵 ID：%d" % query)

        text = str(query or "").strip()
        if not text:
            raise PetAvatarError("精灵标识不能为空")
        if text.isdigit():
            return self.resolve_pet(int(text))

        exact = self._by_exact_name.get(text) or []
        bases = sorted({self.base_race_of(r) for r in exact})
        if len(bases) == 1:
            return bases[0]
        if len(bases) > 1:
            raise PetAvatarError(
                "精灵名「%s」对应多个本体：%s，请改用精确全名或 raceId"
                % (text, "；".join("%s(%d)" % (self.canonical_name(b), b) for b in bases[:5]))
            )

        short = self._by_short_name.get(text) or self._by_short_name.get(_strip_era_prefix(text)) or []
        short_bases = sorted({self.base_race_of(r) for r in short})
        if len(short_bases) == 1:
            return short_bases[0]
        if len(short_bases) > 1:
            raise PetAvatarError(
                "精灵简名「%s」不唯一，匹配到：%s，请使用完整名称或 raceId"
                % (text, "；".join("%s(%d)" % (self.canonical_name(b), b) for b in short_bases[:5]))
            )
        raise PetAvatarError("图鉴中找不到精灵「%s」" % text)

    # ------------------------------------------------------------ 阵型代码自动目标解码
    def _transform_src(self) -> Dict[str, Any]:
        return {"dictionary": self.dictionary, "transform_skills": self.transform_skills}

    def hero_grantor_info(self, race_id: int) -> Tuple[bool, int]:
        """判断精灵是否具备超级英雄授予资格，并返回 `(是否超级英雄, heroSkillNo)`。"""
        base = self.base_race_of(race_id)
        pet = self.dictionary.get(str(race_id)) or {}
        base_pet = self.dictionary.get(str(base)) or {}
        raw_skill = pet.get("heroSkillNo") or base_pet.get("heroSkillNo") or 0
        try:
            skill = int(raw_skill)
        except (TypeError, ValueError):
            skill = 0
        job = pet.get("job") or base_pet.get("job")
        ok, _why = hero_grantor(job, skill)
        return bool(ok), skill

    def hero_skill_of(self, race_id: int) -> int:
        """返回精灵（皮肤沿本体）的有效超级英雄技能号，无资格返回 0。"""
        ok, skill = self.hero_grantor_info(race_id)
        return skill if ok else 0

    def resolve_hero_skill_base(self, skill_id: int, preferred_races: Sequence[int] = ()) -> Optional[int]:
        """由英雄技 ID（如 `307266`）反查本体 raceId（优先在 `preferred_races` 中匹配）。"""
        for race in preferred_races:
            if self.hero_skill_of(race) == skill_id:
                return self.base_race_of(race)
        for race in preferred_races:
            base = self.base_race_of(race)
            if skill_id > 300000 and base == skill_id - 300000:
                return base
        for k, entry in self.dictionary.items():
            if not str(k).isdigit():
                continue
            rid = int(k)
            if self.hero_skill_of(rid) == skill_id:
                return self.base_race_of(rid)
        if skill_id > 300000:
            candidate = skill_id - 300000
            if str(candidate) in self.dictionary or candidate in self.icon_paths:
                return self.base_race_of(candidate)
        return None

    def decode_formation_auto_targets(self, code: str) -> Dict[str, Any]:
        """从阵型代码解析可由试炼阵型面板自动选择的英雄技、契约兽、元能技与幻元技目标。"""
        decoded = decode_formation_code(code)
        ps = decoded.get("ps") if isinstance(decoded.get("ps"), list) else []
        units_by_slot: Dict[int, int] = {}
        board_targets_by_slot: Dict[int, int] = {}
        linked_units: List[Tuple[int, int]] = []
        grantor_linked_units: List[Tuple[int, int]] = []
        summons: List[Dict[str, Any]] = []

        for entry in ps:
            if not isinstance(entry, dict):
                continue
            slot = entry.get("p")
            race = entry.get("r")
            if not isinstance(slot, int) or isinstance(slot, bool) or not isinstance(race, int):
                continue
            units_by_slot[slot] = race
            board_targets_by_slot[slot] = race
            link = entry.get("a")
            if isinstance(link, dict) and isinstance(link.get("r"), int):
                raw_link_slot = link.get("p")
                link_race = int(link["r"])
                link_slot = (
                    int(raw_link_slot)
                    if isinstance(raw_link_slot, int) and not isinstance(raw_link_slot, bool)
                    else slot
                )
                linked_units.append((link_slot, link_race))
                if entry.get("ar") != GAME_LINK_CARRY:
                    grantor_linked_units.append((link_slot, link_race))
                    board_targets_by_slot.setdefault(link_slot, link_race)
                    summons.append({
                        "owner_slot": slot,
                        "owner_race": race,
                        "owner_base": self.base_race_of(race),
                        "owner_name": self.name_of(race),
                        "summonee_race": link_race,
                        "summonee_base": self.base_race_of(link_race),
                        "summonee_name": self.name_of(link_race),
                    })

        # 主精灵 + 契约兽/合体附属精灵统一纳入施法宿主索引，避免契约兽/附属位释放元能技/幻元技时漏检
        all_units: List[Tuple[int, int]] = sorted(units_by_slot.items()) + linked_units
        grantor_units: List[Tuple[int, int]] = sorted(units_by_slot.items()) + grantor_linked_units
        src = self._transform_src()
        self_ids = self_element_skill_ids(src) if self.transform_skills else set()
        sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
        ts = sc.get("ts") if isinstance(sc.get("ts"), dict) else {}
        specs = ts.get("s") if isinstance(ts.get("s"), list) else []

        transforms: List[Dict[str, Any]] = []
        self_transforms: List[Dict[str, Any]] = []

        holder_by_skill: Dict[int, Tuple[int, int]] = {}
        self_holder_by_skill: Dict[int, Tuple[int, int]] = {}
        for slot, race in all_units:
            skill = element_skill_of(src, race)
            if isinstance(skill, dict) and isinstance(skill.get("id"), int):
                holder_by_skill.setdefault(skill["id"], (slot, race))
            self_skill = self_element_skill_of(src, race)
            if isinstance(self_skill, dict) and isinstance(self_skill.get("id"), int):
                self_holder_by_skill.setdefault(self_skill["id"], (slot, race))

        def _find_unit_by_base(
            inferred_base: int,
            preferred_slot: Optional[int] = None,
            pool: Sequence[Tuple[int, int]] = all_units,
        ) -> Optional[Tuple[int, int]]:
            if preferred_slot is not None:
                for s, r in pool:
                    if s == preferred_slot and (r == inferred_base or self.base_race_of(r) == inferred_base):
                        return (s, r)
            for s, r in pool:
                if r == inferred_base or self.base_race_of(r) == inferred_base:
                    return (s, r)
            return None

        for entry in specs:
            if not isinstance(entry, dict):
                continue
            skill_id = entry.get("i")
            if isinstance(skill_id, bool) or not isinstance(skill_id, int):
                continue
            selected = entry.get("s") if isinstance(entry.get("s"), list) else []
            first = selected[0] if selected and isinstance(selected[0], dict) else {}
            target_or_caster_slot = first.get("p")
            if not isinstance(target_or_caster_slot, int):
                continue

            if skill_id in self_ids:
                caster_pair = self_holder_by_skill.get(skill_id)
                if caster_pair is None and skill_id > 500000:
                    caster_pair = _find_unit_by_base(skill_id - 500000, preferred_slot=target_or_caster_slot)
                if caster_pair is None and target_or_caster_slot in board_targets_by_slot:
                    caster_pair = (target_or_caster_slot, board_targets_by_slot[target_or_caster_slot])
                if caster_pair is None:
                    continue
                caster_slot, caster_race = caster_pair
                attr_index = first.get("i")
                if not isinstance(attr_index, int):
                    continue
                attr_id = self_element_attribute(src, skill_id, attr_index)
                attr_name = ATTRIBUTE_NAMES.get(attr_id) if isinstance(attr_id, int) else None
                self_transforms.append({
                    "caster_slot": caster_slot,
                    "caster_race": caster_race,
                    "caster_base": self.base_race_of(caster_race),
                    "caster_name": self.name_of(caster_race),
                    "skill_id": skill_id,
                    "attr_index": attr_index,
                    "attr_id": attr_id,
                    "attr_name": attr_name,
                })
            else:
                target_race = board_targets_by_slot.get(target_or_caster_slot)
                if target_race is None:
                    continue
                caster_pair = holder_by_skill.get(skill_id)
                if caster_pair is None and skill_id > 500000:
                    # 离线图鉴/技能表滞后于最新精灵时，官方转换技号规律为 500000 + 本体 raceId
                    caster_pair = _find_unit_by_base(skill_id - 500000)
                if caster_pair is None:
                    # 离线目录缺技能表时，仅在阵上唯一带任意元素技时兜底，防止多宿主任意猜错
                    all_holders = [
                        (s, r) for s, r in all_units
                        if element_skill_of(src, r) is not None
                    ]
                    if len(all_holders) == 1:
                        caster_pair = all_holders[0]
                    elif not self.transform_skills and len(all_units) == 1:
                        caster_pair = all_units[0]
                caster_slot, caster_race = caster_pair if caster_pair else (None, None)
                transforms.append({
                    "caster_slot": caster_slot,
                    "caster_race": caster_race,
                    "caster_base": self.base_race_of(caster_race) if caster_race is not None else None,
                    "caster_name": self.name_of(caster_race) if caster_race is not None else None,
                    "target_slot": target_or_caster_slot,
                    "target_race": target_race,
                    "target_base": self.base_race_of(target_race),
                    "target_name": self.name_of(target_race),
                    "skill_id": skill_id,
                })

        # 超级英雄候选与代码声明的英雄技（sc.h.i）
        hero_grantors: List[Tuple[int, int, int]] = []
        for slot, race in grantor_units:
            skill = self.hero_skill_of(race)
            if skill:
                hero_grantors.append((slot, race, skill))

        hero_raw = (sc.get("h") or {}).get("i") if isinstance(sc.get("h"), dict) else None
        hero_skill_id = hero_raw if isinstance(hero_raw, int) and not isinstance(hero_raw, bool) and hero_raw > 0 else None
        hero_peers: List[int] = sorted({self.base_race_of(r) for _s, r, _sk in hero_grantors})
        heroes: List[Dict[str, Any]] = []
        if hero_skill_id is not None:
            chosen_hero: Optional[Tuple[int, int]] = None
            for slot, race, skill in hero_grantors:
                if skill == hero_skill_id:
                    chosen_hero = (slot, race)
                    break
            if chosen_hero is None and hero_skill_id > 300000:
                chosen_hero = _find_unit_by_base(hero_skill_id - 300000, pool=grantor_units)
            if chosen_hero is None and len(hero_grantors) == 1:
                chosen_hero = (hero_grantors[0][0], hero_grantors[0][1])
            hero_slot, hero_race = chosen_hero if chosen_hero else (None, None)
            hero_base = self.base_race_of(hero_race) if hero_race is not None else None
            if hero_base is not None and hero_base not in hero_peers:
                hero_peers = sorted({*hero_peers, hero_base})
            heroes.append({
                "hero_slot": hero_slot,
                "hero_race": hero_race,
                "hero_base": hero_base,
                "hero_name": self.name_of(hero_race) if hero_race is not None else ("英雄技 %d" % hero_skill_id),
                "skill_id": hero_skill_id,
            })

        return {
            "units_by_slot": units_by_slot,
            "formation_bases": sorted({self.base_race_of(r) for _s, r in all_units}),
            "hero_peers": hero_peers,
            "heroes": heroes,
            "summons": summons,
            "transforms": transforms,
            "self_transforms": self_transforms,
        }

    # ------------------------------------------------------------ 图像槽位与区域匹配
    def _resolve_candidate_fids(
        self,
        candidate_races: Optional[Sequence[int]] = None,
        candidate_fids: Optional[Sequence[int]] = None,
        include_skin_group: bool = True,
    ) -> List[int]:
        if candidate_fids is not None:
            return [int(fid) for fid in candidate_fids if int(fid) in self.icon_paths]
        if candidate_races is not None:
            out: List[int] = []
            seen = set()
            for race in candidate_races:
                for fid in self.avatar_fids_for(int(race), include_skin_group=include_skin_group):
                    if fid not in seen:
                        seen.add(fid)
                        out.append(fid)
            return out
        return sorted(self.icon_paths)

    def _coarse_top_fids(
        self,
        patch_bgr: np.ndarray,
        size: int,
        mask: np.ndarray,
        border: int,
        corner_cut_ratio: float,
        mask_tr_badge: bool = False,
        top_k: int = 12,
    ) -> List[int]:
        """对全图库先做向量化矩阵粗筛，再把前 top_k 个候选交给 cv2.matchTemplate 精配。"""
        m_bool = mask[:, :, 0] > 0
        key = (int(size), int(border), float(corner_cut_ratio), bool(mask_tr_badge))
        cached = self._matrix_cache.get(key)
        if cached is None:
            fids = sorted(self.icon_paths)
            rows = []
            for fid in fids:
                vec = load_avatar_template(self.icon_paths[fid], size)[m_bool].reshape(-1).astype(np.float32)
                vec = vec - float(vec.mean())
                norm = float(np.linalg.norm(vec))
                rows.append(vec / norm if norm > 1e-6 else vec)
            matrix = np.stack(rows)
            self._matrix_cache[key] = (fids, matrix)
        else:
            fids, matrix = cached

        ph, pw = patch_bgr.shape[:2]
        dy_max = max(0, ph - size)
        dx_max = max(0, pw - size)
        ys = list(range(0, dy_max + 1, 2)) or [0]
        xs = list(range(0, dx_max + 1, 2)) or [0]
        best_scores = np.full(len(fids), -1.0, dtype=np.float32)
        for dy in ys:
            for dx in xs:
                sub = patch_bgr[dy:dy + size, dx:dx + size]
                pvec = sub[m_bool].reshape(-1).astype(np.float32)
                pvec -= float(pvec.mean())
                pnorm = float(np.linalg.norm(pvec))
                if pnorm <= 1e-6:
                    continue
                pvec /= pnorm
                scores = matrix @ pvec
                best_scores = np.maximum(best_scores, scores)
        k = min(int(top_k), len(fids))
        top_indices = np.argpartition(-best_scores, k - 1)[:k]
        return [fids[int(i)] for i in top_indices]

    def match_slot(
        self,
        frame_rgb: np.ndarray,
        box: Tuple[int, int, int, int],
        candidate_races: Optional[Sequence[int]] = None,
        candidate_fids: Optional[Sequence[int]] = None,
        include_skin_group: bool = True,
        icon_size: Optional[int] = None,
        corner_cut_ratio: float = 0.31,
        border: int = 2,
        search_radius: int = 8,
        min_score: float = 0.55,
        mask_tr_badge: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """匹配画面中单个方形精灵头像槽 `box=(x, y, w, h)`，返回最佳 `{face_id, base_race_id, score}`。"""
        results = self.match_slots(
            frame_rgb,
            [box],
            candidate_races=candidate_races,
            candidate_fids=candidate_fids,
            include_skin_group=include_skin_group,
            icon_size=icon_size,
            corner_cut_ratio=corner_cut_ratio,
            border=border,
            search_radius=search_radius,
            min_score=min_score,
            mask_tr_badge=mask_tr_badge,
        )
        return results[0]

    def match_slots(
        self,
        frame_rgb: np.ndarray,
        boxes: Sequence[Tuple[int, int, int, int]],
        candidate_races: Optional[Sequence[int]] = None,
        candidate_fids: Optional[Sequence[int]] = None,
        include_skin_group: bool = True,
        icon_size: Optional[int] = None,
        corner_cut_ratio: float = 0.31,
        border: int = 2,
        search_radius: int = 8,
        min_score: float = 0.55,
        mask_tr_badge: bool = True,
    ) -> List[Optional[Dict[str, Any]]]:
        """批量用四角遮罩 + 透明前景遮罩 NCC 匹配画面上的方形精灵头像框 `[(x, y, w, h), ...]`。"""
        frame_bgr = _to_bgr_frame(frame_rgb)
        fh, fw = frame_bgr.shape[:2]
        fids = self._resolve_candidate_fids(
            candidate_races=candidate_races,
            candidate_fids=candidate_fids,
            include_skin_group=include_skin_group,
        )
        if not boxes or not fids:
            return [None for _ in boxes]

        pad = max(0, int(search_radius))
        out: List[Optional[Dict[str, Any]]] = []
        for x, y, w, h in boxes:
            size = int(icon_size or round((w + h) / 2.0))
            if size < 16:
                out.append(None)
                continue
            coarse_mask = build_corner_mask(
                size,
                border=border,
                corner_cut_ratio=corner_cut_ratio,
                mask_tr_badge=mask_tr_badge,
            )
            x0 = max(0, int(x) - pad)
            y0 = max(0, int(y) - pad)
            x1 = min(fw, int(x) + int(w) + pad)
            y1 = min(fh, int(y) + int(h) + pad)
            patch = frame_bgr[y0:y1, x0:x1]
            # 若窗口边裁得比模板还小则退回精确 box 缩放到 size
            if patch.shape[0] < size or patch.shape[1] < size:
                cx0, cy0 = max(0, int(x)), max(0, int(y))
                cx1, cy1 = min(fw, int(x) + int(w)), min(fh, int(y) + int(h))
                sub = frame_bgr[cy0:cy1, cx0:cx1]
                if sub.size == 0:
                    out.append(None)
                    continue
                patch = cv2.resize(sub, (size, size), interpolation=cv2.INTER_AREA)
            # 跳过纯黑/纯灰空白格
            core_x0, core_x1 = max(0, int(x)), min(fw, int(x) + int(w))
            core_y0, core_y1 = max(0, int(y)), min(fh, int(y) + int(h))
            core = frame_bgr[core_y0:core_y1, core_x0:core_x1]
            if core.size == 0 or float(core.std(axis=(0, 1)).max()) < 8.0:
                out.append(None)
                continue

            search_fids = fids
            if len(fids) > 24 and candidate_races is None and candidate_fids is None:
                search_fids = self._coarse_top_fids(
                    patch, size, coarse_mask, border, corner_cut_ratio,
                    mask_tr_badge=mask_tr_badge, top_k=12,
                )

            best_fid = None
            best_score = -1.0
            for fid in search_fids:
                path = self.icon_paths[fid]
                tmpl = load_avatar_template(path, size)
                tmpl_mask = load_avatar_mask(
                    path, size,
                    border=border,
                    corner_cut_ratio=corner_cut_ratio,
                    mask_tr_badge=mask_tr_badge,
                )
                res = _safe_match_map(patch, tmpl, tmpl_mask)
                score = float(res.max())
                if score > best_score:
                    best_score = score
                    best_fid = fid

            if best_fid is not None and best_score >= min_score:
                base = self.resolve_face_to_base(best_fid)
                out.append({
                    "face_id": best_fid,
                    "base_race_id": base,
                    "name": self.canonical_name(base) if base is not None else str(best_fid),
                    "score": round(best_score, 4),
                })
            else:
                out.append(None)
        return out

    def scan_avatar_roi(
        self,
        frame_rgb: np.ndarray,
        roi: Tuple[int, int, int, int],
        target_races: Sequence[int],
        scales: Sequence[int] = (54, 60, 66, 74),
        corner_cut_ratio: float = 0.31,
        border: int = 2,
        include_skin_group: bool = True,
        min_score: float = 0.55,
        mask_tr_badge: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """在指定区域 `roi=(x0, y0, x1, y1)` 内多尺度搜索目标精灵头像，返回中心点击坐标 `(cx, cy)`。"""
        frame_bgr = _to_bgr_frame(frame_rgb)
        fh, fw = frame_bgr.shape[:2]
        x0, y0, x1, y1 = [int(v) for v in roi]
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(fw, x1), min(fh, y1)
        patch = frame_bgr[y0:y1, x0:x1]
        if patch.size == 0:
            return None

        fids = self._resolve_candidate_fids(
            candidate_races=target_races,
            include_skin_group=include_skin_group,
        )
        best: Optional[Dict[str, Any]] = None
        for size in scales:
            size = int(size)
            if patch.shape[0] < size or patch.shape[1] < size:
                continue
            for fid in fids:
                path = self.icon_paths[fid]
                tmpl = load_avatar_template(path, size)
                tmpl_mask = load_avatar_mask(
                    path, size,
                    border=border,
                    corner_cut_ratio=corner_cut_ratio,
                    mask_tr_badge=mask_tr_badge,
                )
                res = _safe_match_map(patch, tmpl, tmpl_mask)
                _, max_val, _, max_loc = cv2.minMaxLoc(res)
                score = float(max_val)
                if best is None or score > best["score"]:
                    cx = x0 + int(max_loc[0]) + size // 2
                    cy = y0 + int(max_loc[1]) + size // 2
                    base = self.resolve_face_to_base(fid)
                    best = {
                        "face_id": fid,
                        "base_race_id": base,
                        "name": self.canonical_name(base) if base is not None else str(fid),
                        "score": round(score, 4),
                        "scale": size,
                        "center": (cx, cy),
                        "box": (x0 + int(max_loc[0]), y0 + int(max_loc[1]), size, size),
                    }
        if best is not None and best["score"] >= min_score:
            return best
        return None

    def match_attribute_slots(
        self,
        frame_rgb: np.ndarray,
        boxes: Sequence[Tuple[int, int, int, int]],
        min_score: float = 0.55,
        search_radius: int = 8,
    ) -> List[Optional[Dict[str, Any]]]:
        """匹配幻元技属性面板图标 `boxes=[(x, y, w, h), ...]` ↔ `web/assets/official/attr/*.png`。"""
        attr_files = {
            p.stem: p for p in self.attr_dir.glob("*.png")
            if p.stem in ATTRIBUTE_NAMES.values()
        } if self.attr_dir.is_dir() else {}
        if not boxes or not attr_files:
            return [None for _ in boxes]

        frame_bgr = _to_bgr_frame(frame_rgb)
        fh, fw = frame_bgr.shape[:2]
        pad = max(0, int(search_radius))
        out: List[Optional[Dict[str, Any]]] = []
        for x, y, w, h in boxes:
            size = int(round((w + h) / 2.0))
            if size < 16:
                out.append(None)
                continue
            x0, y0 = max(0, int(x) - pad), max(0, int(y) - pad)
            x1, y1 = min(fw, int(x) + int(w) + pad), min(fh, int(y) + int(h) + pad)
            patch = frame_bgr[y0:y1, x0:x1]
            if patch.shape[0] < size or patch.shape[1] < size:
                out.append(None)
                continue
            core = frame_bgr[max(0, int(y)):min(fh, int(y) + int(h)),
                             max(0, int(x)):min(fw, int(x) + int(w))]
            if core.size == 0 or float(core.std(axis=(0, 1)).max()) < 8.0:
                out.append(None)
                continue

            # 属性图标近似圆形，裁外框 3px 即可，不需要去四角
            mask = build_corner_mask(size, border=3, corner_cut_ratio=0.18)
            best_name = None
            best_score = -1.0
            for attr_name, path in attr_files.items():
                tmpl = load_avatar_template(path, size)
                res = _safe_match_map(patch, tmpl, mask)
                score = float(res.max())
                if score > best_score:
                    best_score = score
                    best_name = attr_name

            if best_name is not None and best_score >= min_score:
                out.append({"attr_name": best_name, "score": round(best_score, 4)})
            else:
                out.append(None)
        return out
