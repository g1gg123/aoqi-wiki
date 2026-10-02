"""图鉴职业编号解析与基础职业判定。"""
import re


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
    names = {1: "神速", 2: "神攻", 3: "神平衡", 4: "神盾"}
    for number in job_codes(job):
        if number < 0:
            return None
        if number % 10 in names:
            return names[number % 10]
    return None


def is_speed(job):
    return any(number in (21, 31) for number in job_codes(job))
