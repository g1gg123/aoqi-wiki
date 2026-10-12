"""Behavior regressions found during review of the UI specification implementation."""
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node unavailable")
def test_review_metadata_refresh_and_star_replacement():
    script = r'''
import assert from 'node:assert/strict';
import * as meta from './web/js/sim/meta.js';
import * as quota from './web/js/sim/quota.js';
import {occupantsAt} from './web/js/sim/side.js';
const index = meta.buildIndex([{race_id:166645,name:'本体',element_name:'神无极',
  base_job:'神盾',special_jobs:[{code:40,name:'天觉者'}],job_known:true}]);
const wb = meta.metaForUnit(index,{race:166645,role:'main',slot:4},
  {extras:{p4:{whiteboard:{element:'21'}}}},{});
assert.equal(wb.element,'神草');
assert.equal(wb.base,'神攻');
assert.equal(meta.specialText(wb),'无');
const plain = meta.metaForUnit(index,{race:166645,role:'main',slot:4},{extras:{}},{});
assert.equal(plain.element,'神无极');
const realSide={formation:{ps:[{p:4,r:166645}]},extras:{p4:{whiteboard:{element:'22'}}}};
assert.equal(meta.metaForUnit(index,occupantsAt(realSide,4)[0],realSide,{}).element,'神水');
assert.deepEqual(meta.racesOfSide(realSide),[166645]);
const actualName=meta.metaOf(index,166645,{names:{166645:'实际皮肤名'}});
assert.equal(actualName.name,'实际皮肤名');
assert.equal(actualName.base,'神盾');
assert.match(quota.equipmentPanelNote({active:false,modeled:false},true),/未计入/);
assert.match(quota.equipmentPanelNote({active:true},false),/没有有效面板/);
assert.doesNotMatch(quota.equipmentPanelNote({},true),/已计入|照常计入/);
let busy = true, renders = 0, queue = [];
const refresh = meta.deferRefreshWhileDragging(()=>busy,()=>renders++,fn=>queue.push(fn));
refresh(); refresh();
assert.equal(renders,0);
assert.equal(queue.length,1);
queue.shift()();
assert.equal(renders,0);
busy=false;
queue.shift()();
assert.equal(renders,1);
const complete = await meta.ensureMeta(index,[166645],()=>{throw Error('unneeded fetch');});
assert.equal(complete,index);
const noRecords = await meta.ensureMeta(index,[999],async()=>({pets:[]}));
assert.equal(noRecords,index);
const q={stars:[{id:1,position:1,base:true,counted:false,twinkled:false},
  {id:357,position:1,base:false,counted:false,twinkled:false}]};
const segments=[[],[{id:1,lit:true},{id:357,lit:true,twinkle:false}]];
const replacement=quota.setStarAt(segments,q,1,{id:353,lit:true});
assert.equal(replacement[1][0].id,1);
assert.equal(replacement[1][1].twinkle,false);          // 新装上的星灵默认不闪耀（规格 §2.3）
const twinkled=quota.setStarAt(segments,q,1,{id:353,lit:true,twinkle:true});
assert.equal(twinkled[1][1].twinkle,true);              // 显式「装上并闪耀」
// 基座识别按 base，不能按新的 counted（= 是否闪耀）
assert.deepEqual(quota.baseIdsOf(q,1),[1]);
assert.equal(quota.starsAt(segments,1,q).length,1);
// 闪耀上限：未满 3 颗可以闪耀；已满 3 颗时未闪耀的禁用（中文原因）
const full={limit:3,used:3,twinkle:3,over:false,stars:[],bases:[]};
assert.equal(quota.canTwinkle({limit:3,used:2,over:false}, {twinkle:false}).ok,true);
assert.equal(quota.canTwinkle(full, {twinkle:false}).ok,false);
assert.match(quota.canTwinkle(full, {twinkle:false}).reason,/闪耀已满 3 颗/);
assert.equal(quota.canTwinkle(full, {twinkled:true}).ok,true);   // 已闪耀的可以保持/取消
console.log('review behavior regressions passed');
'''
    result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr


def test_special_job_codes_42_43_are_not_base_jobs():
    from aoqi_sim.jobs import display_jobs
    table = {"32": {"nm": "魔法神攻"}, "42": {"nm": "物理幻元师"},
             "43": {"nm": "魔法幻元师"}}
    shown = display_jobs("42-43-32", table)
    assert shown["special_names"] == ["幻元师"]
    assert display_jobs("43-24", table)["base"] == "神盾"
    assert display_jobs("91", table)["base"] is None
