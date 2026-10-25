# -*- coding: utf-8 -*-
"""用「巡游截图」批量重建界面指纹。

配合 `rank_capture.py auto --no-verify --shot-dir <目录>`（或 `sweep.py --no-verify --shot-dir`）
用：巡游一次会把每个界面拍 2 帧（`arena.bmp` / `arena-1.bmp`），这个脚本按状态名分组、
逐组挑点写回 `state_probes.json`——界面大面积改版时不用一个个页面手动校准。

用法：
    python tools/arena_rank/rebuild_from_shots.py tmp\arena-shots            # 写回指纹文件
    python tools/arena_rank/rebuild_from_shots.py tmp\arena-shots --dry-run  # 只打印结果

校验失败步骤拍的 `unknown-NN-<状态>.bmp` 不参与（可能是上一个页面），需要人工看过后
用 `calibrate_states.py <状态> --from-bmp <那张图>` 单独处理。
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from arena_rank import calibrate_states, ui
except ImportError:  # 直接当脚本运行
    import calibrate_states  # type: ignore
    import ui  # type: ignore


def _state_of(stem):
    """文件名（不含 .bmp）→ 状态名。

    `ui.save_current` 存的是 `<状态>-<HHMMSS>.bmp` / `<状态>-1-<HHMMSS>.bmp`，
    旧格式是 `<状态>.bmp` / `<状态>-1.bmp`：先去掉 6 位时间戳，再去掉帧序号。
    （2026-10-24 时间戳没去掉，`arena-1` 被当成另一个界面、同界面第 2 帧变成反例，
    所有候选都被剔光。）
    """
    if "-" in stem:
        head, tail = stem.rsplit("-", 1)
        if tail.isdigit() and len(tail) == 6:
            stem = head
    if "-" in stem:
        head, tail = stem.rsplit("-", 1)
        if tail.isdigit() and len(tail) == 1:  # 帧序号只有一位；step-01 的 01 是步骤号
            stem = head
    return stem


def shot_of(path):
    """截图属于哪一次拍摄：文件名里的 6 位时间戳；旧格式没有时间戳返回空串（算同一次）。"""
    stem = os.path.basename(path)[:-4]
    if "-" in stem:
        tail = stem.rsplit("-", 1)[1]
        if tail.isdigit() and len(tail) == 6:
            return tail
    return ""


def states_in(directory):
    """扫目录里的 BMP → `{状态名: [路径...]}`。

    `xxx.bmp` / `xxx-1.bmp` 归到同一个状态（多帧）；`unknown-*` 前缀（校验失败步骤拍的）
    跳过。目录不存在或读不了返回空字典。
    """
    found = {}
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return found
    for name in names:
        if not name.lower().endswith(".bmp"):
            continue
        state = name[:-4]
        if state.startswith("unknown-"):
            continue
        state = _state_of(state)
        found.setdefault(state, []).append(os.path.join(directory, name))
    return found


def recognized_states(pixels, offset, states=None):
    """用当前指纹认这张图是哪些界面（可能 0 个或多个）。"""
    found = []
    for state in (states if states is not None else sorted(ui.STATE_SPECS)):
        try:
            if ui.match_state(None, state, pixels=pixels, offset=offset):
                found.append(state)
        except Exception:  # noqa: BLE001 坏图/越界不影响其他图
            continue
    return found


def relabel(loaded, offset, log=print):
    """按「当前指纹认出来的界面」纠正截图标签，返回 `{界面: [(拍摄时间, 帧), ...]}`。

    `loaded` 是 `{文件名标签: [(拍摄时间, 帧), ...]}`（读图失败的值是异常，跳过）。

    巡游模式是点完固定等 1.8 秒就拍，界面第一次加载慢时拍到的还是上一个界面
    （2026-10-24 实测：`paiwei_rank` 拍到排位主面板、`arena_defend` 拍到详细榜单、
    `lobby` 拍到守阵弹窗和「大神攻略」页、`paiwei_defend` 拍到大厅上的广告弹窗）。
    直接按文件名重建会把别的界面写成指纹，所以：
    - 一张图被别的界面的现有指纹**唯一**认出来 → 改归到那个界面；
    - 被多个界面认出来（指纹本身打架）→ 丢掉；
    - 谁都不认，但本界面的指纹认得出同组别的帧 → 这帧多半拍错了，丢掉；
    - 谁都不认、同组也没有一帧被认出（指纹可能失效）→ 按文件名保留，交给后面的多次拍摄检查。
    """
    result = {}
    for label, frames in sorted(loaded.items()):
        if isinstance(frames, Exception):
            continue
        found_each = [recognized_states(pixels, offset) for _shot, pixels in frames]
        label_works = any(label in found for found in found_each)
        for index, ((shot, pixels), found) in enumerate(zip(frames, found_each)):
            target = label
            if found and label not in found:
                if len(found) > 1:
                    log("  %s 第 %d 帧：同时像 %s，丢弃" % (label, index + 1, "、".join(found)))
                    continue
                target = found[0]
                log("  %s 第 %d 帧：文件名是「%s」，但画面是「%s」，已改归"
                    % (label, index + 1, label, target))
            elif not found and label_works:
                log("  %s 第 %d 帧：现有指纹认得出同组其他截图、却不认这张，疑似拍错，丢弃"
                    % (label, index + 1))
                continue
            result.setdefault(target, []).append((shot, pixels))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="用巡游截图批量重建界面指纹")
    parser.add_argument("directory", help="截图目录（--shot-dir 的输出）")
    parser.add_argument("--file", default=None,
                        help="指纹文件路径（默认 tools/arena_rank/state_probes.json）")
    parser.add_argument("--want", type=int, default=14, help="每个状态最多挑几个点")
    parser.add_argument("--size", type=int, default=12, help="块边长")
    parser.add_argument("--offset", default="8,31", help="内容偏移，默认 8,31")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    parser.add_argument("--force", action="store_true",
                        help="现有指纹仍然认得出全部截图的界面也重建（默认跳过）")
    args = parser.parse_args(argv)

    path = args.file or os.path.join(HERE, "state_probes.json")
    try:
        offset = calibrate_states._parse_offset(args.offset)  # noqa: SLF001 复用参数解析
    except ValueError as exc:
        print(exc)
        return 2

    groups = states_in(args.directory)
    if not groups:
        print("目录里没有可用的界面截图：%s" % args.directory)
        print("先用巡游拍照跑一次：double-click tools\\arena_rank\\shot_states_run.cmd")
        return 2

    document = calibrate_states._load_document(path)  # noqa: SLF001 同一个指纹文件
    ui.STATE_SPECS, ui.STATE_PROBES = ui.parse_state_probes(document)
    loaded = {}
    for state, paths in groups.items():
        try:
            loaded[state] = [(shot_of(item), calibrate_states.read_bmp(item)) for item in paths]
        except (OSError, ValueError) as exc:
            loaded[state] = exc
            print("  %-14s 跳过（读图失败：%s）" % (state, exc))
    labelled = relabel(loaded, offset)
    known = set(ui.STATE_SPECS) if ui.STATE_SPECS else set()
    done = []
    for state in sorted(labelled):
        if known and state not in known:
            print("  %-14s 跳过（不是已登记的界面名）" % state)
            continue
        shots = {shot for shot, _pixels in labelled[state]}
        frames = [pixels for _shot, pixels in labelled[state]]
        if state in ui.STATE_SPECS and not args.force and all(
                ui.match_state(None, state, pixels=pixels, offset=offset) for pixels in frames):
            print("  %-14s %2d 帧，现有指纹全部认得出，不重建（要重建加 --force）"
                  % (state, len(frames)))
            continue
        if len(shots) < 2 and not args.force:
            # 同一次拍的两帧只隔 0.25 秒，拍错了也会互相「印证」；至少要两次独立拍摄对得上
            print("  %-14s 跳过（只有 %d 次拍摄，至少要 2 次不同时间拍到同一界面；确认画面无误可加 --force）"
                  % (state, len(shots)))
            continue
        # 其他界面的截图都当反例：挑出来的点必须能把这个界面和别的界面分开
        negatives = [pixels for other, items in sorted(labelled.items())
                     if other != state for _shot, pixels in items]
        regions = calibrate_states.regions_for(state)
        points = calibrate_states.pick_points(frames, want=args.want, size=args.size,
                                              offset=offset, regions=regions,
                                              negatives=negatives)
        if len(points) < 4:
            print("  %-14s 跳过（候选太少：%d）" % (state, len(points)))
            continue
        required = calibrate_states.required_for(len(points))
        zone_groups = calibrate_states.region_groups(points, calibrate_states.zones_for(state))
        document = calibrate_states.merge_state_points(
            document, state, points, required, offset=offset, groups=zone_groups)
        print("  %-14s %2d 帧 → %2d 个点，门槛 %d，分区 %s"
              % (state, len(frames), len(points), required, zone_groups))
        done.append(state)

    if not done:
        print("没有需要重建的状态，未写文件。")
        return 0
    if args.dry_run:
        print("--dry-run：不写文件（本会更新 %d 个状态：%s）" % (len(done), "、".join(done)))
        return 0
    calibrate_states.write_probes(path, document)
    print("已写入 %s：更新 %d 个状态（%s）。" % (path, len(done), "、".join(done)))
    print("下一步：跑一次「5 人试点」确认界面校验正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
