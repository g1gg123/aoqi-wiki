"""资源版本解析（start.xml + versiondata）与带缓存的下载器。"""
import glob
import os
import time
import xml.etree.ElementTree as ET
from collections import namedtuple
from urllib.parse import urlparse

import requests

from aoqi_client import provenance as provenance_mod
from aoqi_client.swf import SwfError, binary_blobs

BASE = "https://aoqi.100bt.com/play/"
NEEDED = {
    "interfaces": "library/interfaces",
    "petdictionarydata": "pet/petdictionarydata",
    "petdictionarydataupdate": "pet/petdictionarydataupdate",
    "battleconfig": "battleconfig/battleconfig",
    # 养成配置（星神 / 天迹星轮 / 源兽神觉 / 元魂）
    "petbadgeservice": "petbadge/petbadgeservice",
    "astrolabeservice": "astrolabe/astrolabeservice",
    "stargodservice": "stargodv3/stargodservice",
    "sacredequipmentservice": "sacredequipment/sacredequipmentservice",
    # 开战初始化与敌方面板（精灵基础种族值 / 养成模板 / 关卡布阵）
    "petdataservice": "pet/petdataservice",
    "idealpetservice": "idealpet/idealpetservice",
    "configureformation": "configureformation/configureformation",
    # 转换技配置（元素技 / 赋能技 / 幻元技）：formationservice 的 cinit 常量 TransformSkillConfig
    "formationservice": "formation/formationservice",
    # 特殊精灵的自由切换形态表：MultipleFormPetConfig.FORM_CONF（组 → 同组 raceId，2–4 个）
    "multipleformpet": "multipleformpet/multipleformpetservice",
    "arenav3service": "arenav3/arenav3service",
    # 排位赛守阵防御之力：QCBuffConfig.BUFF_DETAIL（25 条，字段 id/name/describe/handler）
    "qualifyingcompetitionservice": "qualifyingcompetition/qualifyingcompetitionservice",
}
# 可选资源：读者（sources.load_sources）缺表时能降级，所以离线缓存里没有、或下载失败时
# 只记警告与来源清单状态，不让整个入口失败；其余资源仍按「缺失即报错」的严格口径。
OPTIONAL = frozenset(["multipleformpet", "qualifyingcompetitionservice"])
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

class Resources(namedtuple("_Resources", "files version urls")):
    """保留三字段元组合同；来源信息是可选附加属性，不参与解包。"""

    def __new__(cls, files, version, urls, provenance=None):
        result = super(Resources, cls).__new__(cls, files, version, urls)
        result.provenance = provenance
        return result


class ResourceError(Exception):
    pass


class FetchError(Exception):
    pass


def parse_start(text):
    """返回 (版本清单版本号, 热更新覆盖表 {路径: 版本})。"""
    try:
        root = ET.fromstring(text.lstrip("﻿ \r\n\t"))
    except ET.ParseError as e:
        raise ResourceError("start.xml 不是有效的 XML：%s" % e)
    version = (root.findtext("v") or "").strip()
    if not version:
        raise ResourceError("start.xml 缺少 <v> 版本号")
    overrides = {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    return version, overrides


def parse_versiondata(swf_bytes):
    """从 versiondata SWF 内嵌的 <version> XML 读出 {路径: 版本}。"""
    try:
        blobs = binary_blobs(swf_bytes)
    except SwfError as e:
        raise ResourceError("版本清单 SWF 损坏：%s" % e)
    for blob in blobs.values():
        text = blob.decode("utf-8", "replace").lstrip("﻿")
        if "<version" not in text[:300]:
            continue
        try:
            root = ET.fromstring(text)
        except ET.ParseError as e:
            raise ResourceError("版本清单 XML 无效：%s" % e)
        return {f.get("n"): f.get("v") for f in root.iter("f") if f.get("n") and f.get("v")}
    raise ResourceError("版本清单 SWF 中没有 <version> 数据")


def resolve_version(path, overrides, manifest):
    """资源路径 → (有效版本, 选择依据)；找不到时 (None, None)。

    `start.xml` 的热更新覆盖项优先于 versiondata 清单，依据逐条返回而不是只给版本号。
    """
    version = overrides.get(path)
    if version:
        return version, provenance_mod.BASIS_OVERRIDE
    version = manifest.get(path)
    if version:
        return version, provenance_mod.BASIS_MANIFEST
    return None, None


def resolve(path, overrides, manifest):
    version = overrides.get(path) or manifest.get(path)
    if not version:
        raise ResourceError("版本清单中找不到资源 %s" % path)
    return "%s%s~%s.swf" % (BASE, path, version)


class Downloader:
    def __init__(self, cache_dir, delay=0.5, retries=3, refresh=False,
                 session=None, sleep=time.sleep, clock=time.monotonic):
        self.cache_dir = cache_dir
        self.delay = delay
        self.retries = retries
        self.refresh = refresh
        self.session = session or requests.Session()
        self.sleep = sleep
        self.clock = clock
        self._last = None

    def get_bytes(self, url, cache=True):
        path = os.path.join(self.cache_dir, *urlparse(url).path.strip("/").split("/"))
        if cache and not self.refresh and os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        data = self._download(url)
        if cache:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"  # 先写临时文件再替换，避免残缺缓存
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        return data

    def _download(self, url):
        last_err = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(2 ** (attempt - 1))  # 1s、2s、4s
            self._throttle()
            try:
                r = self.session.get(url, timeout=15, headers={"User-Agent": UA})
                if r.status_code != 200:
                    raise FetchError("HTTP %d" % r.status_code)
                # CDN 偶尔返回 200 的错误页：.swf 内容必须带 SWF 签名，否则不缓存、按失败重试
                if url.endswith(".swf") and r.content[:3] not in (b"FWS", b"CWS", b"ZWS"):
                    raise FetchError("返回内容不是 SWF 文件")
                return r.content
            except (requests.RequestException, FetchError) as e:
                last_err = e
        raise FetchError("%s 下载失败：%s" % (url, last_err))

    def _throttle(self):
        if self._last is not None:
            wait = self.delay - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()


def _cached_path(cache_dir, path):
    return os.path.join(cache_dir, "play", *path.split("/"))


def _only_candidate(pattern, label, explicit=None):
    """在缓存里找唯一的 `<路径>~<版本>.swf`；多个候选时要求显式指定，不按时间或文件名猜。"""
    candidates = sorted(glob.glob(pattern))
    if not candidates:
        raise ResourceError("缓存里没有 %s（%s）" % (label, pattern))
    if explicit is not None:
        target = "%s~%s.swf" % (pattern[:-len("~*.swf")], explicit)
        if target not in candidates:
            raise ResourceError("缓存里没有 %s 的显式版本 %s（候选：%s）"
                                % (label, explicit, "、".join(os.path.basename(x) for x in candidates)))
        return target
    if len(candidates) > 1:
        raise ResourceError("缓存里 %s 有多个版本：%s；请用显式版本指定（不按时间或文件名大小猜）"
                            % (label, "、".join(os.path.basename(x) for x in candidates)))
    return candidates[0]


def offline_fetch(cache_dir, keys=None, log=print, start=None, versions=None, provenance=None):
    """**不联网**从本地缓存读资源（规格 E1 的「显式离线输入」）。

    - `start`：可选的 start.xml 内容（bytes/str）或路径；不传时在缓存里找唯一的 `start~*.xml`，
      都没有就不用覆盖表（版本依据写「版本清单（versiondata）」）；
    - 版本清单：按 start 里的版本找 `versiondata~<v>.swf`，找不到即报错；
      没有 start 时才使用缓存里唯一的 `versiondata~*.swf`；
    - `versions`：{key: 版本} 显式指定时优先，依据写「显式版本」；
    - 每个资源必须能在缓存里找到对应的 `<路径>~<版本>.swf`，否则报错并列出候选，
      **不按 mtime 或文件名大小猜版本**；本函数只读，不写缓存、不联网。
    """
    overrides, manifest, start_note = {}, {}, "离线未提供 start.xml：版本只按 versiondata 清单"
    if start is None:
        found = sorted(glob.glob(os.path.join(cache_dir, "play", "start~*.xml")))
        if len(found) == 1:
            start = found[0]
        elif len(found) > 1:
            # 缓存会随着每次联网刷新积累多份 start.xml（文件名是毫秒时间戳）。内容完全一致
            # 时不存在版本歧义，直接采用其中一份；内容不同才是真的多版本，要求显式指定。
            unique = {}
            for candidate in found:
                unique.setdefault(_read(candidate), candidate)
            if len(unique) == 1:
                start = next(iter(unique.values()))
                log("离线资源：缓存里有 %d 份内容相同的 start.xml，采用 %s"
                    % (len(found), os.path.basename(start)))
            else:
                raise ResourceError("缓存里有多个 start.xml：%s；请用 start 显式指定"
                                    % "、".join(os.path.basename(x) for x in found))
    if start is not None:
        if isinstance(start, bytes):
            text = start.decode("utf-8", "replace")
        elif isinstance(start, str) and os.path.exists(start):
            with open(start, "rb") as stream:
                text = stream.read().decode("utf-8", "replace")
        else:
            text = str(start)
        version, overrides = parse_start(text)
        manifest_file = os.path.join(cache_dir, "play", "versiondata~%s.swf" % version)
        if not os.path.exists(manifest_file):
            raise ResourceError("start.xml 指定的版本清单不存在：%s；不能改用其他版本" % manifest_file)
        manifest = parse_versiondata(_read(manifest_file))
        start_note = "离线 start.xml（热更新覆盖 %d 项）+ 版本清单 %s" % (len(overrides), version)
        log("离线资源：%s" % start_note)
    else:
        manifest_file = _only_candidate(os.path.join(cache_dir, "play", "versiondata~*.swf"),
                                        "版本清单 versiondata")
        manifest = parse_versiondata(_read(manifest_file))
        log("离线资源：%s（%s）" % (start_note, os.path.basename(manifest_file)))
    files, urls, records = {}, {}, []
    for key, path in NEEDED.items():
        if keys is not None and key not in keys:
            continue
        explicit = (versions or {}).get(key)
        if explicit:
            version, basis = explicit, provenance_mod.BASIS_EXPLICIT
        else:
            version, basis = resolve_version(path, overrides, manifest)
            if not version:
                if key in OPTIONAL:
                    _skip_optional(records, key, path, None, None, None,
                                   "版本清单中找不到资源 %s" % path, log)
                    continue
                raise ResourceError("版本清单中找不到资源 %s" % path)
        try:
            target = _only_candidate(_cached_path(cache_dir, path) + "~*.swf", path,
                                     explicit=version)
        except ResourceError as exc:
            # 显式指定的版本找不到仍报错（用户点名要它）；可选资源只是缓存里缺这个版本时跳过
            if key not in OPTIONAL or explicit:
                raise
            _skip_optional(records, key, path, "%s%s~%s.swf" % (BASE, path, version),
                           version, basis, str(exc), log)
            continue
        data = _read(target)
        files[key] = data
        record = provenance_mod.resource_record(
            key, path, data, "%s%s~%s.swf" % (BASE, path, version), version, basis,
            source=provenance_mod.SOURCE_OFFLINE)
        records.append(record)
        urls[key] = record["url"]
        log("离线读取 %s（%s）" % (urls[key], basis))
    version_of_manifest = (manifest_file.rsplit("~", 1)[-1].split(".")[0]
                           if "~" in os.path.basename(manifest_file) else None)
    snap = provenance_mod.snapshot(records, [], note=start_note + "；只读本地缓存，未联网",
                                   manifest_version=version_of_manifest)
    if provenance is not None:
        provenance.update(snap)
    return Resources(files, version_of_manifest, urls, snap)


def _skip_optional(records, key, path, url, version, basis, reason, log,
                   source=provenance_mod.SOURCE_OFFLINE, status="缓存缺失（可选资源，已跳过）"):
    """可选资源缺失：记一条来源记录（状态 + 原因）并打警告，调用方继续读其他资源。"""
    records.append(provenance_mod.resource_record(
        key, path, None, url, version, basis, source=source,
        extra={"status": status, "reason": reason}))
    log("警告：可选资源 %s 不可用，已跳过（%s）" % (path, reason))


def _read(path):
    with open(path, "rb") as stream:
        return stream.read()


def fetch_all(downloader, now_ms=None, log=print, keys=None, provenance=None):
    """按 start.xml → versiondata → 各资源 的顺序下载，返回 Resources。

    keys 为 NEEDED 中的键名列表，只下载这些资源；为 None 时全部下载。

    `Resources.provenance` 是新追加的可选字段（来源清单：版本选择依据、最终 URL、SHA-256、
    大小、来源），旧的三元组用法不受影响。`provenance` 参数可再传一个 dict，函数会把同一份
    清单写进去，便于旧调用点按原样取 `files` 的同时拿到来源信息。
    """
    stamp = now_ms if now_ms is not None else int(time.time() * 1000)
    start = downloader.get_bytes("%sstart~%d.xml" % (BASE, stamp), cache=False)
    version, overrides = parse_start(start.decode("utf-8", "replace"))
    log("资源版本：%s（热更新覆盖 %d 项）" % (version, len(overrides)))
    manifest = parse_versiondata(downloader.get_bytes("%sversiondata~%s.swf" % (BASE, version)))
    files, urls, records = {}, {}, []
    for key, path in NEEDED.items():
        if keys is not None and key not in keys:
            continue
        resolved, basis = resolve_version(path, overrides, manifest)
        if not resolved:
            if key in OPTIONAL:
                _skip_optional(records, key, path, None, None, None,
                               "版本清单中找不到资源 %s" % path, log,
                               source=provenance_mod.SOURCE_ONLINE, status="清单缺失（可选资源，已跳过）")
                continue
            raise ResourceError("版本清单中找不到资源 %s" % path)
        url = "%s%s~%s.swf" % (BASE, path, resolved)
        urls[key] = url
        log("下载 %s" % urls[key])
        try:
            data = downloader.get_bytes(url)
        except FetchError as exc:
            if key in OPTIONAL:
                urls.pop(key, None)
                _skip_optional(records, key, path, url, resolved, basis, str(exc), log,
                               source=provenance_mod.SOURCE_ONLINE,
                               status="下载失败（可选资源，已跳过）")
                continue
            # 关键资源失败仍要失败，但把资源路径、状态与原因留在来源清单里（传了 provenance 时）
            records.append(provenance_mod.resource_record(
                key, path, None, url, resolved, basis, source=provenance_mod.SOURCE_ONLINE,
                extra={"status": "下载失败", "reason": str(exc)}))
            snap = provenance_mod.snapshot(records, [], note="线上 fetch 中断：%s" % exc)
            if provenance is not None:
                provenance.update(snap)
            raise
        files[key] = data
        records.append(provenance_mod.resource_record(
            key, path, data, url, resolved, basis, source=provenance_mod.SOURCE_ONLINE,
            extra={"status": "已下载"}))
    snap = provenance_mod.snapshot(
        records, [], note="线上 fetch：start.xml 热更新覆盖优先于 versiondata 清单；"
                          "版本取覆盖/清单值，不用文件时间或最大文件名推断",
        manifest_version=version)
    if provenance is not None:
        provenance.update(snap)
    return Resources(files, version, urls, snap)
