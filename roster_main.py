"""抓包读取背包与精灵仓库中精灵的养成属性，并解读阵型代码（JSON + Excel）。"""
import argparse
import os
import sys

from aoqi_client.abc import AbcError
from aoqi_client.avm import AvmError
from aoqi_client.capture import CaptureError, is_admin, run_capture
from aoqi_client.extract import ExtractError, create_param_names, extract_pets
from aoqi_client.formation_code import (FormationCodeError, build_slots, decode, pets_by_base,
                                        race_info)
from aoqi_client.gamemsg import MessageError, find_pet_records, parse_pet
from aoqi_client.lingchu import LINGCHU_PREFIX
from aoqi_client.pcap import PcapError, server_streams
from aoqi_client.progconfig import ConfigError, load_config
from aoqi_client.progression import decode_pet
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_client.roster_export import iso_time, write_json, write_xlsx
from aoqi_client.roster_merge import MergeError, load_previous, merge_history, merge_pets
from aoqi_client.swf import SwfError

DICT_KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate")
PROG_KEYS = ("petbadgeservice", "astrolabeservice", "stargodservice", "sacredequipmentservice")
SELF_CHECK_MARK = "特殊属性与服务器不一致"
# 游戏服端口：My奥奇传说Pro 常用 8000，Air奥奇传说 常用 8001，默认同时抓/解两端口
DEFAULT_PORTS = (8000, 8001)
# 管理员 PowerShell 默认在 C:\Windows\system32，默认目录一律相对于程序所在目录
HERE = os.path.dirname(os.path.abspath(__file__))


def _parse_ports(text):
    if text is None:
        return DEFAULT_PORTS
    if isinstance(text, (tuple, list, set)):
        ports = [int(item) for item in text]
    else:
        ports = [int(item.strip()) for item in str(text).split(",") if item.strip()]
    if not ports:
        raise ValueError("端口列表不能为空")
    return tuple(ports)


def load_pets(pcap_path, ports=DEFAULT_PORTS):
    """返回 (精灵记录列表, warnings, 首包时间戳, 仓库列表)。"""
    with open(pcap_path, "rb") as f:
        data = f.read()
    streams = server_streams(data, port=ports)
    records, warehouse, warnings = find_pet_records(streams)
    pets = []
    for raw, source in records:
        p, w = parse_pet(raw)
        p["source"] = source
        pets.append(p)
        warnings += w
    stamps = [s.first_ts for s in streams if s.first_ts is not None]
    return pets, warnings, (min(stamps) if stamps else None), warehouse


def warehouse_pending(warehouse, pets, info):
    """列出仓库中尚未抓到完整数据的灵初精灵。"""
    if warehouse is None:
        return []
    pet_ids = set()
    for pet in pets:
        try:
            pet_ids.add(int(pet["instance_id"]))
        except (KeyError, TypeError, ValueError):
            continue
    pending = []
    for elite, key in ((True, "elite"), (False, "normal")):
        for item in warehouse.get(key, []):
            try:
                iid = int(item["id"])
                rid = int(item["ri"])
            except (KeyError, TypeError, ValueError):
                continue
            base = info.get(rid, {}).get("base", rid)
            base_name = info.get(base, {}).get("name", "")
            if not base_name.startswith(LINGCHU_PREFIX) or iid in pet_ids:
                continue
            pending.append({"instance_id": iid, "name": item.get("n"), "race_id": rid,
                            "base_name": base_name, "level": item.get("lv"), "elite": elite})
    return pending


def _pending_id(item):
    try:
        return int(item["instance_id"])
    except (KeyError, TypeError, ValueError):
        return None


def enrich(pets, info, warnings):
    """补上本体 raceId、本体名、品质。"""
    for p in pets:
        i = info.get(p["race_id"])
        if i is None:
            warnings.append("图鉴里查不到精灵 %s 的 raceId %s" % (p["name"], p["race_id"]))
            i = {"base": p["race_id"], "quality": ""}
        p["base_race_id"] = i["base"]
        p["base_name"] = info.get(i["base"], {}).get("name", "未知")
        p["quality"] = i["quality"]


def decode_progression(pets, files, warnings):
    """解码养成信息并算出强化/抵抗之力，返回自检不一致的精灵数；配置不可用时返回 None。"""
    if not all(k in files for k in PROG_KEYS):
        return None
    try:
        cfg = load_config(files)
    except (ConfigError, SwfError, AbcError, AvmError) as e:
        warnings.append("养成配置加载失败：%s，强化/抵抗与养成信息未解码" % e)
        return None
    mismatched = 0
    for p in pets:
        prog, w = decode_pet(p["raw"], cfg)
        p["strengthen_power"] = prog["strengthen_power"]
        p["resist_power"] = prog["resist_power"]
        p["progression"] = prog
        warnings += w
        if any(SELF_CHECK_MARK in x for x in w):
            mismatched += 1
    return mismatched


def run(pcap_path, code, downloader, out_dir, log=print, replace=False, ports=DEFAULT_PORTS):
    """replace=False（默认）时把本次抓到的精灵并入已有的 roster.json，见 roster_merge。"""
    decoded = None
    if code:
        try:
            decoded = decode(code)
        except FormationCodeError as e:
            log("阵型代码有误：%s" % e)
            return 1
    try:
        pets, warnings, captured_at, warehouse = load_pets(pcap_path, ports=ports)
    except (OSError, PcapError, MessageError) as e:
        log("读取抓包失败：%s" % e)
        return 1
    try:
        res = fetch_all(downloader, log=log, keys=DICT_KEYS + PROG_KEYS)
    except (FetchError, ResourceError) as e:
        # 养成模块出问题不能连累第一期功能：退回只下载图鉴
        try:
            res = fetch_all(downloader, log=log, keys=DICT_KEYS)
        except (FetchError, ResourceError) as e2:
            log("资源下载失败：%s" % e2)
            return 1
        warnings.append("养成配置下载失败：%s，强化/抵抗与养成信息未解码" % e)
    try:
        names = create_param_names(res.files["interfaces"])
        dict_pets = extract_pets(res.files["petdictionarydata"], names)
        dict_pets.update(extract_pets(res.files["petdictionarydataupdate"], names))
    except (SwfError, AbcError, AvmError, ExtractError) as e:
        log("图鉴解析失败：%s（如果是缓存文件损坏，可加 --refresh 重新下载）" % e)
        return 1

    info = race_info(dict_pets)
    enrich(pets, info, warnings)
    mismatched = decode_progression(pets, res.files, warnings)
    pack_count = sum(1 for pet in pets if pet["source"] == "背包")
    warehouse_count = sum(1 for pet in pets if pet["source"] == "仓库")
    pets.sort(key=lambda p: p.get("power") or 0, reverse=True)
    json_path = os.path.join(out_dir, "roster.json")
    xlsx_path = os.path.join(out_dir, "roster.xlsx")
    history, merge_note = None, None
    old = None
    if not replace:
        try:
            old = load_previous(json_path)
        except MergeError as e:
            log("%s。为避免丢失已有数据，本次未写入；确认可以覆盖时请加 --replace" % e)
            return 1
        seen = iso_time(captured_at)
        history = merge_history(old) + [{"source": pcap_path, "captured_at": seen, "count": len(pets),
                                         "pack": pack_count, "warehouse": warehouse_count}]
        if old is not None:
            pets, st = merge_pets(old["pets"], pets, seen, old.get("captured_at"))
            merge_note = "本次抓到 %d 只（更新 %d，新增 %d），保留未抓到的 %d 只" % (
                st["updated"] + st["added"], st["updated"], st["added"], st["kept"])
        else:
            pets = [dict(p, last_seen=seen) for p in pets]

    seen = iso_time(captured_at)
    if warehouse is not None:
        pending = {"captured_at": seen, "pets": warehouse_pending(warehouse, pets, info)}
    elif old is not None and old.get("warehouse_pending") is not None:
        pending = dict(old["warehouse_pending"])
        pet_ids = set()
        for pet in pets:
            try:
                pet_ids.add(int(pet["instance_id"]))
            except (KeyError, TypeError, ValueError):
                continue
        pending["pets"] = [item for item in pending.get("pets", [])
                            if _pending_id(item) not in pet_ids]
    else:
        pending = None
    slots = None
    if decoded is not None:
        try:
            slots, w = build_slots(decoded, pets_by_base(pets, info), info)
        except FormationCodeError as e:
            log("阵型代码有误：%s" % e)
            return 1
        warnings += w

    os.makedirs(out_dir, exist_ok=True)
    write_json(json_path, pets, slots, code, decoded, res.version, pcap_path, captured_at, warnings,
               history=history, warehouse_pending=pending)
    result = 0
    try:
        write_xlsx(xlsx_path, pets, slots, warehouse_pending=pending)
    except PermissionError:
        log("无法写入 %s：文件可能正被 Excel 打开，请关闭后重新运行" % xlsx_path)
        result = 1

    summary = "完成：精灵 %d 只（本次背包 %d、仓库 %d）" % (len(pets), pack_count, warehouse_count)
    if merge_note:
        summary += "（%s）" % merge_note
    if slots is not None:
        used = [s for s in slots if s["base_race_id"] is not None]
        summary += "，阵型 %d 格（已匹配 %d，未拥有 %d）" % (
            len(used), sum(1 for s in used if s["pet"]), sum(1 for s in used if not s["pet"]))
    if mismatched is not None:
        summary += "，养成自检不一致 %d 只" % mismatched
    # 先列警告、再打印汇总，避免警告很多时汇总被刷到屏幕外
    for w in warnings:
        log("  " + w)
    log(summary + "，警告 %d 条" % len(warnings))
    if pending and pending.get("pets"):
        pending_pets = pending["pets"]
        log("仓库中还有 %d 只灵初精灵没有完整数据，请打开精灵仓库逐只点开后重新抓包：" % len(pending_pets))
        names = ["%s（%s）" % (pet.get("name") or "", pet.get("level") if pet.get("level") is not None else "")
                 for pet in pending_pets]
        for start in range(0, len(names), 8):
            log("、".join(names[start:start + 8]))
    log("输出：%s%s" % (json_path, "" if result else "，" + xlsx_path))
    return result


def main(argv=None, admin=is_admin, capture=run_capture):
    # Windows 控制台可能是 GBK，遇到无法编码的字符时替换，不让程序崩溃
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="抓包读取奥奇传说背包与精灵仓库中精灵的养成属性，并解读阵型代码")
    p.add_argument("--code", help="阵型代码（AQ 开头、LEGEND 结尾）")
    p.add_argument("--pcap", help="读取已有的 pcapng 抓包文件；不传则自动抓包（需要管理员权限）")
    p.add_argument("--out", default=os.path.join(HERE, "output"), help="输出目录（默认为程序目录下的 output）")
    p.add_argument("--cache", default=os.path.join(HERE, "cache"), help="资源缓存目录（默认为程序目录下的 cache）")
    p.add_argument("--capture-dir", default=os.path.join(HERE, "capture"),
                   help="自动抓包时抓包文件的保存目录（默认为程序目录下的 capture）")
    p.add_argument("--ports", default="8000,8001",
                   help="游戏服务器端口，逗号分隔（默认 8000,8001，同时兼容 My奥奇传说Pro 与 Air奥奇传说）")
    p.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载资源")
    p.add_argument("--delay", type=float, default=0.5, help="两次请求之间的最小间隔（秒）")
    p.add_argument("--replace", action="store_true",
                   help="覆盖已有的 roster.json/xlsx（默认把本次抓到的精灵并入已有导出）")
    a = p.parse_args(argv)
    try:
        try:
            ports = _parse_ports(a.ports)
        except ValueError as e:
            print("端口参数有误：%s" % e)
            return 1
        if a.code:
            try:
                decode(a.code)
            except FormationCodeError as e:   # 尽早报错，不用等抓包
                print("阵型代码有误：%s" % e)
                return 1
        pcap = a.pcap
        if not pcap:
            if not admin():
                print("抓包需要管理员权限，请用管理员 PowerShell 运行，或用 --pcap 读取已有文件")
                return 1
            try:
                try:
                    pcap = capture(a.capture_dir, ports=ports)
                except TypeError:
                    pcap = capture(a.capture_dir)
            except CaptureError as e:
                print("抓包失败：%s" % e)
                return 1
            print("抓包文件：%s（下次可用 --pcap 直接解析）" % pcap)
        run_kwargs = {"replace": a.replace}
        if ports != DEFAULT_PORTS:
            run_kwargs["ports"] = ports
        return run(pcap, a.code, Downloader(a.cache, delay=a.delay, refresh=a.refresh), a.out,
                   **run_kwargs)
    except KeyboardInterrupt:
        print("已取消")
        return 1
    except Exception as e:  # 兜底：给出可读提示而不是堆栈
        print("内部错误：%s: %s（可尝试加 --refresh 重新下载资源；如仍失败，请重新抓包）"
              % (type(e).__name__, e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
