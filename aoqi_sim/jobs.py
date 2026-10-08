"""图鉴职业编号解析与基础职业判定。"""
import re

# 基础职业名（job 编号个位 1–4）；插件条件与筛选里写的也是这几个名字
BASE_JOBS = ("神速", "神攻", "神平衡", "神盾")
_BASE_NAMES = {1: "神速", 2: "神攻", 3: "神平衡", 4: "神盾"}


def job_codes(job):
    if job is None or isinstance(job, bool) or not isinstance(job, (int, str)):
        return []
    if isinstance(job, int):
        return [job]
    try:
        return [int(part.strip()) for part in re.split(r"[-,]", job)]
    except ValueError:
        return []


def base_job(job):
    """复合职业从左向右跳过通灵师、超级英雄等非基础职业。"""
    for number in job_codes(job):
        if number < 0:
            return None
        if number % 10 in _BASE_NAMES:
            return _BASE_NAMES[number % 10]
    return None


def is_speed(job):
    return any(number in (21, 31) for number in job_codes(job))


def has_job_code(job, codes):
    """复合职业里是否包含指定职业编号（两位数写法，如神召唤师 26/36、超级英雄 29/39）。"""
    return any(number in codes for number in job_codes(job))
