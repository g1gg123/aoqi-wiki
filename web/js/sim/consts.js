// 试用模拟器常量：属性、职业、阵型加成、关联种类、白板范围
export const WHITEBOARD_RACE = 166645;
export const ELEMENTS = { "21": "神草", "22": "神水", "23": "神火", "24": "神暗", "25": "神光", "26": "神灵", "27": "神无极", "28": "神幻" };
export const JOB_KIND = { "2": "物理", "3": "魔法" };          // job 十位
export const JOB_ROLE = { "1": "神速", "2": "神攻", "3": "神平衡", "4": "神盾", "5": "神英雄", "6": "神召唤师",
  "7": "神巨人", "8": "通灵师", "9": "超级英雄" };            // job 个位
export const AFFIXES = ["无加成", "超物攻 +5%", "超魔攻 +5%", "双防 +10%", "暴击率 +15%", "防暴率 +20%",
  "命中率 +20%、抵抗之力 +20", "闪避率 +20%、强化之力 +50", "破击率 +20%", "格挡率 +20%"];
export const LINK_KINDS = { 契约: undefined, 召唤: 1, 神使: 2 };   // 阵型代码 ar
export const WB_RANGES = { "生命": [10000000, 1000000000], "超物攻": [100000, 3000000], "超魔攻": [100000, 3000000],
  "超物防": [100000, 3000000], "超魔防": [100000, 3000000] };
export const TRIAL_SCENE = "精灵试用";
// 拖拽落点：阵格用数字格号，下阵区用这个常量（side.applyDrop 与 grid 的下阵区共用同一口径）
export const DROP_ZONE = "zone";
// 两位编号之外的职业（官方 PetJob 枚举）；双职业写作「40-22」或「19,29-23」这样的组合
export const JOB_EXTRA = { "17": "赋能师", "18": "赋能师", "19": "元素师", "20": "元素师",
  "40": "天觉者", "41": "天觉者", "42": "幻元师", "43": "幻元师" };
// 复合职业的分隔符：图鉴 `job` 用 `-`（物魔两段）与 `,`（多职业组合，如 `19,29-23`）混写；
// 只按 `-` 拆会把 `19,26` 整串当成一个编号、显示成「职业19,26」。两种分隔符都要拆。
const JOB_SEP = /[-,]/;
function oneJob(s) {
  if (JOB_EXTRA[s]) return JOB_EXTRA[s];
  return JOB_KIND[s[0]] && JOB_ROLE[s[1]] ? JOB_KIND[s[0]] + JOB_ROLE[s[1]] : "职业" + s;
}
export function jobLabel(job) {
  const s = String(job || "");
  return s ? s.split(JOB_SEP).map(oneJob).join("、") : "";
}

// 界面职业名去掉「物理／魔法」前缀（P04）：内部仍用原 job 编号与攻击类型，不改任何条件引擎
function oneJobPlain(s) {
  if (JOB_EXTRA[s]) return JOB_EXTRA[s];
  return JOB_ROLE[s[1]] ? JOB_ROLE[s[1]] : "职业" + s;
}
export function jobLabelPlain(job) {
  const s = String(job || "");
  return s ? s.split(JOB_SEP).map(oneJobPlain).join("、") : "";
}
// 攻击类型取自 job 十位（2 物理、3 魔法），与展示用的职业名分开
export function attackKindOf(job) {
  const s = String(job || "");
  return JOB_KIND[s[0]] || "";
}

// ---------------------------------------------------------------- P07 面板分组
// 面板里的比例项：内部 0.6 = 60%（服务器口径），显示必须乘 100，绝不能把 0.6 显示成 0.6%
export const PANEL_RATE_KEYS = ["暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"];
export const PANEL_ATTACK_KEYS = ["超物攻", "超魔攻"];
export const PANEL_DEFENSE_KEYS = ["超物防", "超魔防"];
// 强化之力／抵抗之力是定值，单独列出（不是比例）
export const PANEL_POWER_KEYS = ["强化之力", "抵抗之力"];
export const OVERRIDE_FIELDS = PANEL_POWER_KEYS.slice();
// 官方颜色分类在离线缓存里没有直接字段（见 aoqi_sim/scheme.py 顶部证据），一律标「未分类」，不按名字猜红金
export const UNCLASSIFIED_COLOR = "未分类";

// 比例数值 → 百分数文本；未知返回 null（调用方显示「未知」并给原因）
export function percentText(value, digits) {
  if (value === null || value === undefined || typeof value !== "number" || !Number.isFinite(value)) return null;
  const n = value * 100;
  const text = Math.abs(n - Math.round(n)) < 1e-9 ? String(Math.round(n)) : n.toFixed(digits == null ? 1 : digits);
  return text + "%";
}

// 定值 → 整数文本；未知返回 null
export function intText(value) {
  if (value === null || value === undefined || typeof value !== "number" || !Number.isFinite(value)) return null;
  return Math.round(value).toLocaleString("zh-CN");
}

// ---------------------------------------------------------------- P06 覆盖值
// 覆盖值解析：空输入 = 清除覆盖（不是 0）；只接受有限非负整数；
// 拒绝布尔、负数、小数、NaN/Infinity、非数字文本。返回 {ok:true,value} 或 {ok:true,clear} 或 {ok:false,reason}
export function parseOverrideValue(raw) {
  if (typeof raw === "boolean") return { ok: false, reason: "覆盖值不能是布尔值" };
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return { ok: false, reason: "覆盖值必须是有限数值（不接受 NaN／Infinity）" };
    if (raw < 0) return { ok: false, reason: "覆盖值不能为负数" };
    if (!Number.isInteger(raw)) return { ok: false, reason: "强化／抵抗之力是定值，覆盖值应为整数" };
    if (!Number.isSafeInteger(raw)) return { ok: false, reason: "覆盖值超出可精确表示的范围" };
    return { ok: true, value: raw };
  }
  const text = String(raw === null || raw === undefined ? "" : raw).trim();
  if (text === "") return { ok: true, clear: true };                 // 空输入表示清除覆盖，不是 0
  if (!/^\+?\d+$/.test(text)) {
    if (/^[-+]?\d*\.\d+$/.test(text) || /^[-+]?\d+(\.\d+)?[eE][-+]?\d+$/.test(text)) {
      return { ok: false, reason: "强化／抵抗之力是定值，覆盖值应为整数（不接受小数）" };
    }
    if (text.startsWith("-")) return { ok: false, reason: "覆盖值不能为负数" };
    return { ok: false, reason: "覆盖值应为非负整数（0 允许；留空表示清除覆盖）" };
  }
  const value = Number(text);
  if (!Number.isFinite(value)) return { ok: false, reason: "覆盖值必须是有限数值" };
  if (!Number.isSafeInteger(value)) return { ok: false, reason: "覆盖值超出可精确表示的范围" };
  return { ok: true, value };
}

// 写入一个覆盖字段：字段名必须在 OVERRIDE_FIELDS 内（错误字段拒绝），返回 {ok, override, cleared?, value?, reason?}
export function setOverrideField(override, field, raw) {
  const out = Object.assign({}, override || {});
  if (!OVERRIDE_FIELDS.includes(field)) {
    return { ok: false, reason: "面板覆盖只支持 " + OVERRIDE_FIELDS.join("、") + "（收到 " + field + "）", override: out };
  }
  const parsed = parseOverrideValue(raw);
  if (!parsed.ok) return { ok: false, reason: field + "：" + parsed.reason, override: out };
  if (parsed.clear) delete out[field]; else out[field] = parsed.value;
  return { ok: true, override: out, cleared: !!parsed.clear, value: parsed.value };
}
