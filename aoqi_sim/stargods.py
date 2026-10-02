"""背包星神编码 → 自动装配用的星神插件。

星神编码形如 "71:8:71#66:8:66#70:8:80"：用 `#` 分成若干槽位，每槽为「编号:等级:槽位类型」。
槽位类型 79/80 是万变金星格/万变红星格，此时第一个数就是该格选定的星神。
编号在配置里查不到时用 "星神#<编号>" 记名，不能静默丢弃。
"""


def parse_stargods(code):
    """星神编码 → 生效的星神编号列表，按出现顺序去重。

    `code` 为 None、空串或某槽不是三个整数时跳过那一槽；全部无效时返回 []。
    """
    if not code:
        return []
    out = []
    for slot in str(code).split("#"):
        try:
            fields = [int(x) for x in slot.split(":")]
        except ValueError:
            continue
        if len(fields) != 3:
            continue
        if fields[0] not in out:
            out.append(fields[0])
    return out


def stargod_plugin_ids(code, stargod_cfg, plugin_ids):
    """星神编码 → (已建模的插件 ID, 未建模的星神名称)，两个列表都按出现顺序。

    stargod_cfg 是 `load_sources` 的 `src["cfg"].stargod`：{星神编号: {"name", "levels"}}，
    键可能是 int 或 str。插件 ID 为 "星神:" + 名称；不在 plugin_ids 里的按未建模记名。
    """
    cfg = stargod_cfg or {}
    known = plugin_ids or ()
    ids, missing = [], []
    for number in parse_stargods(code):
        item = cfg.get(number)
        if item is None:
            item = cfg.get(str(number))
        name = str(item.get("name") or "") if isinstance(item, dict) else ""
        if not name:
            name = "星神#%d" % number            # 配置里查不到这个编号
        pid = "星神:" + name
        if pid in known:
            ids.append(pid)
        else:
            missing.append(name)
    return ids, missing
