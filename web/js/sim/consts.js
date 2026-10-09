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
// 两位编号之外的职业（官方 PetJob 枚举）；双职业写作「40-22」这样的组合
export const JOB_EXTRA = { "17": "赋能师", "18": "赋能师", "19": "元素师", "20": "元素师",
  "40": "天觉者", "41": "天觉者", "42": "幻元师", "43": "幻元师" };
function oneJob(s) {
  if (JOB_EXTRA[s]) return JOB_EXTRA[s];
  return JOB_KIND[s[0]] && JOB_ROLE[s[1]] ? JOB_KIND[s[0]] + JOB_ROLE[s[1]] : "职业" + s;
}
export function jobLabel(job) {
  const s = String(job || "");
  return s ? s.split("-").map(oneJob).join("、") : "";
}
