"""对比两份 coverage --lingchu 的 lingchu-status.json：未建模子句总数，以及每只精灵的改善与倒退。

用法：python tools/compare_coverage.py <旧 lingchu-status.json> <新 lingchu-status.json>
"""
import json, sys
a = json.load(open(sys.argv[1], encoding='utf-8'))
b = json.load(open(sys.argv[2], encoding='utf-8'))
rank = {'已覆盖': 0, '部分': 1, '未建模': 2}
na = sum(len(s['clauses']) for s in a['spirits'])
nb = sum(len(s['clauses']) for s in b['spirits'])
print('未建模子句', na, '→', nb)
sa = {s['race_id']: s for s in a['spirits']}
for s in b['spirits']:
    o = sa.get(s['race_id'])
    if o is None:
        continue
    if rank[s['state']] > rank[o['state']] or len(s['clauses']) > len(o['clauses']):
        print('倒退', s['race_id'], s['name'], o['state'], '→', s['state'], len(o['clauses']), '→', len(s['clauses']))
        for c in s['clauses']:
            if c not in o['clauses']:
                print('   新增', c.replace('\n', ' '))
    elif rank[s['state']] < rank[o['state']] or len(s['clauses']) < len(o['clauses']):
        print('改善', s['race_id'], s['name'], o['state'], '→', s['state'], len(o['clauses']), '→', len(s['clauses']))
