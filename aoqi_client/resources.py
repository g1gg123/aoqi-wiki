"""资源版本解析（start.xml + versiondata）与带缓存的下载器。"""
import os
import time
import xml.etree.ElementTree as ET
from collections import namedtuple
from urllib.parse import urlparse

import requests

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
    "arenav3service": "arenav3/arenav3service",
}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

Resources = namedtuple("Resources", "files version urls")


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


def fetch_all(downloader, now_ms=None, log=print, keys=None):
    """按 start.xml → versiondata → 各资源 的顺序下载，返回 Resources。

    keys 为 NEEDED 中的键名列表，只下载这些资源；为 None 时全部下载。
    """
    stamp = now_ms if now_ms is not None else int(time.time() * 1000)
    start = downloader.get_bytes("%sstart~%d.xml" % (BASE, stamp), cache=False)
    version, overrides = parse_start(start.decode("utf-8", "replace"))
    log("资源版本：%s（热更新覆盖 %d 项）" % (version, len(overrides)))
    manifest = parse_versiondata(downloader.get_bytes("%sversiondata~%s.swf" % (BASE, version)))
    files, urls = {}, {}
    for key, path in NEEDED.items():
        if keys is not None and key not in keys:
            continue
        urls[key] = resolve(path, overrides, manifest)
        log("下载 %s" % urls[key])
        files[key] = downloader.get_bytes(urls[key])
    return Resources(files, version, urls)
