"""还原 library/interfaces 里 CalProperty.getValue 的「展示面板」公式。

用法：
    PYTHONUTF8=1 python .survey/panelcalc.py

做法：getValue 是一串「if (请求的属性 == EXT_<X>) 则算出该属性并 return」的块。
每块形如
    L = level × growRatio
    (c1 × L × RACE_X) + (c1×3 × INDIVIDUAL_X × L) + (k × L)
      + EQUIPMENTS_X + EXT_X     ← 都以 getValueDirectly 直取
    × (1 + PERCENT_X)
本脚本按 EXT_ 守卫切块，抽出系数与加减项，输出 .survey/面板公式.json 与 .md。
标注：系数是从字节码顺序读出来的（事实）；「对应哪一项」是按 AVM2 栈序推断的（推断）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import asm  # noqa: E402

SURVEY = os.path.dirname(os.path.abspath(__file__))
KEY = "library/interfaces"
CLASS = "CalProperty"
METHOD = "getValue"


def symbolic(abc, ops):
    """把 AVM2 指令流做一次符号求值，得到每个 returnvalue 的表达式（忠实翻译）。"""
    stack, locals_, out = [], {}, []
    for pos, op, args in ops:
        text = asm.arg_text(abc, op, args)
        if op in ("findpropstrict", "findproperty", "getlex"):
            stack.append(text)       # 作用域里查到的类/对象，压栈
        elif op == "getproperty":
            if stack:                # getproperty 弹出接收者，压入属性名
                stack.pop()
            stack.append(text)
        elif op in ("pushdouble", "pushbyte", "pushshort", "pushint", "pushuint"):
            stack.append(text)
        elif op == "getlocal":
            stack.append(locals_.get(text, "local%s" % text))
        elif op.startswith("getlocal") and op[8:].isdigit():
            stack.append(locals_.get(op[8:], "local%s" % op[8:]))
        elif op == "setlocal":
            locals_[text] = stack.pop() if stack else "?"
        elif op.startswith("setlocal") and op[8:].isdigit():
            locals_[op[8:]] = stack.pop() if stack else "?"
        elif op in ("multiply", "add", "subtract", "divide"):
            b = stack.pop() if stack else "?"
            a = stack.pop() if stack else "?"
            sign = {"multiply": "*", "add": "+", "subtract": "-", "divide": "/"}[op]
            stack.append("(%s %s %s)" % (a, sign, b))
        elif op in ("ifne", "ifeq", "iflt", "ifle", "ifgt", "ifge",
                    "ifnlt", "ifnle", "ifngt", "ifnge", "ifstricteq", "ifstrictne"):
            for _ in range(2):          # 二元比较：弹出比较双方
                if stack:
                    stack.pop()
        elif op in ("iftrue", "iffalse"):
            if stack:                   # 一元判断：只弹出一个
                stack.pop()
        elif op in ("pop", "not", "kill", "coerce", "coerce_a", "coerce_s", "coerce_i", "coerce_d"):
            if op == "pop" and stack:
                stack.pop()
            elif op == "not" and stack:
                top = stack.pop()
                stack.append("!(%s)" % top)
        elif op in ("callproperty", "callpropvoid"):
            argc = args[1] if len(args) > 1 else 0
            call_args = []
            for _ in range(argc):
                call_args.insert(0, stack.pop() if stack else "?")
            recv = stack.pop() if stack else "?"
            stack.append("%s(%s)" % (text, ", ".join([recv] + call_args)))
        elif op == "pushscope":
            if stack:
                stack.pop()
        elif op in ("convert_d", "convert_i", "convert_b", "coerce"):
            pass
        elif op == "returnvalue":
            out.append({"pos": pos, "expr": stack[-1] if stack else "?"})
            stack = []
    return out


def main():
    abcs = asm.load(KEY)
    abc, ins, cl = asm.find_class(abcs, CLASS)
    if abc is None:
        raise SystemExit("找不到 %s" % CLASS)
    index = None
    for trait in ins["traits"]:
        if abc.name(trait["name"]) == METHOD:
            index = trait["method"]
    ops = asm.disassemble(abc.bodies[index])
    exprs = symbolic(abc, ops)

    blocks = []
    current = None
    for pos, op, args in ops:
        text = asm.arg_text(abc, op, args)
        if op == "getproperty" and text.startswith("EXT_"):
            current = {"guard": text, "pos": pos, "ops": []}
            blocks.append(current)
            continue
        if current is None:
            continue
        if op in ("pushdouble", "pushbyte", "pushshort", "pushint"):
            current["ops"].append(("num", text))
        elif op in ("multiply", "add", "subtract", "divide"):
            current["ops"].append(("op", op))
        elif op in ("getproperty", "getlex") and text.startswith(("RACE_", "INDIVIDUAL_",
                                                                 "LEARN_", "EQUIPMENTS_",
                                                                 "PERCENT_", "EXT_")):
            current["ops"].append(("prop", text))
        elif op in ("callproperty", "callpropvoid"):
            current["ops"].append(("call", text))
        elif op == "returnvalue":
            current["ops"].append(("ret", "return"))
    # 每个块只保留到第一个 ret
    cleaned = []
    for block in blocks:
        seq = []
        for item in block["ops"]:
            seq.append(item)
            if item[0] == "ret":
                break
        cleaned.append({"guard": block["guard"], "pos": block["pos"],
                        "nums": [v for k, v in seq if k == "num"],
                        "props": [v for k, v in seq if k == "prop"],
                        "calls": [v for k, v in seq if k == "call"],
                        "has_return": any(k == "ret" for k, _ in seq),
                        "seq": ["%s %s" % (k, v) for k, v in seq]})

    with open(os.path.join(SURVEY, "面板公式.json"), "w", encoding="utf-8") as stream:
        json.dump({"blocks": cleaned, "exprs": exprs}, stream, ensure_ascii=False, indent=1)

    lines = ["# 客户端展示面板公式（`CalProperty.getValue`）", "",
             "出处：`library/interfaces` 的 `CalProperty`（方法 %d），由 `.survey/panelcalc.py` 还原。" % index,
             "每块以 `if (请求的属性 == EXT_<X>)` 开头；`L = level × growRatio`（字节码位置 174～182）。",
             "系数是字节码里 pushdouble/pushbyte 的原值（事实）；下面每个表达式是按 AVM2 栈序做的忠实翻译（推断）。",
             "", "## 忠实翻译的表达式（每个 returnvalue 一条）", "",
             "| 位置 | 表达式 |", "|---|---|"]
    for item in exprs:
        lines.append("| %d | `%s` |" % (item["pos"], item["expr"]))
    lines += ["", "## 逐块（以 EXT_ 守卫切分）", "",
              "| 守卫属性 | 位置 | 数值常量 | 参与属性 | 有 returnvalue |",
              "|---|---|---|---|---|"]
    for block in cleaned:
        lines.append("| `%s` | %d | %s | %s | %s |"
                     % (block["guard"], block["pos"], "、".join(block["nums"]) or "（无）",
                        "、".join(block["props"][:8]) or "（无）",
                        "是" if block["has_return"] else "否"))
    lines += ["", "## 逐块指令序列", ""]
    for block in cleaned:
        lines.append("### %s（位置 %d）" % (block["guard"], block["pos"]))
        lines.append("")
        lines.append("```")
        lines.append(" ".join(block["seq"]))
        lines.append("```")
        lines.append("")
    with open(os.path.join(SURVEY, "面板公式.md"), "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    print("共 %d 块，写出 面板公式.json 与 面板公式.md" % len(cleaned))


if __name__ == "__main__":
    main()
