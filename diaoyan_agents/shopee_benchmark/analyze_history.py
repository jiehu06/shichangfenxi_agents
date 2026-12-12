# -*- coding: utf-8 -*-
"""
analyze_history.py
解析 ShopDora 类目详情页（/my/category/history）的市场分析，给"是否适合公司进入"打 0-100 分。

输入:
    --text <page.txt>    详情页文本（技能 capture 模式抓的 page.txt）
    --json <api.json>    详情页接口 JSON（能拿到增长率等趋势字段时更准）

输出:
    Markdown 报告（默认打印，--out 写文件）

打分模型（0-100）:
    总分 = 0.75 × 指标健康度 + 0.25 × 趋势健康度 − 结构扣分
    - 指标健康度: 复用 analyze_output 的逐指标区间打分(需求40/竞争30/波动30)
    - 趋势健康度: 销量/销售额增长率；拿不到就给中性分 60 并注明
    - 结构扣分: 头部占比>60% −8；卖家集中度>70% −5；新品数量<5 −5
    - 一票否决(G1-G6)触发时, 总分封顶 45, 结论记为"不建议进入"

用法:
    python analyze_history.py --text page.txt
    python analyze_history.py --json history.json --out report.md
"""
import argparse
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import analyze_output as ao  # noqa: E402

DEFAULT_DB = ao.DEFAULT_DB
NUM = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
WAN = re.compile(r"^\s*" + NUM + r"\s*万\s*$")


def _num(text):
    """'27.24万' -> 272400；'590,390.11' -> 590390.11；'8.21%' -> 8.21"""
    if text is None:
        return None
    s = str(text).strip().replace(",", "").replace("R$", "").replace("￥", "")
    m = WAN.match(s)
    if m:
        return float(m.group(1).replace(",", "")) * 10000
    s = s.replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _section(text, start_kw, end_kws):
    i = text.find(start_kw)
    if i < 0:
        return ""
    body = text[i + len(start_kw):]
    end = len(body)
    for kw in end_kws:
        j = body.find(kw)
        if 0 <= j < end:
            end = j
    return body[:end]


def _pick(section, label):
    """在文本片段里取 '标签 ... 数值' 的第一个数值(允许 R$ 前缀/万/%)"""
    m = re.search(re.escape(label) + r"[\s:：]*(?:R\$|￥|\$)?\s*" + NUM + r"\s*(万|%)?", section)
    if not m:
        return None
    return _num(m.group(1) + (m.group(2) or ""))


def parse_text(text):
    """从详情页文本解析 类目/头部/新品 三块"""
    out = {"category": {}, "head": {}, "new": {}, "trend": {}}
    cat = _section(text, "类目总览", ["头部产品", "头部", "新品"])
    head = _section(text, "头部产品", ["新品", "卖家分析", "品牌分析", "市场分析"])
    new = _section(text, "新品产品", ["卖家分析", "品牌分析", "市场分析", "温馨提示"])
    if not new:
        new = _section(text, "新品", ["卖家分析", "品牌分析", "市场分析"])

    if cat:
        out["category"] = {
            "样本数": _pick(cat, "样本数"),
            "卖家数": _pick(cat, "卖家数"),
            "卖家来源占比": _pick(cat, "卖家来源占比"),
            "品牌数": _pick(cat, "品牌数"),
            "月销量": _pick(cat, "月销量"),
            "月销售额": _pick(cat, "月销售额"),
            "平均价格": _pick(cat, "平均价格"),
            "平均评分": _pick(cat, "平均评分"),
            "平均评分数": _pick(cat, "平均评分数"),
            "平均点赞数": _pick(cat, "平均点赞数"),
            "卖家集中度": _pick(cat, "卖家集中度"),
            "品牌集中度": _pick(cat, "品牌集中度"),
        }
    if head:
        out["head"] = {
            "样本数": _pick(head, "样本数"),
            "卖家数": _pick(head, "卖家数"),
            "月销量": _pick(head, "月销量"),
            "月销售额": _pick(head, "月销售额"),
            "平均价格": _pick(head, "平均价格"),
            "平均评分": _pick(head, "平均评分"),
            "平均评分数": _pick(head, "平均评分数"),
            "头部销量占比": _pick(head, "头部销量占比"),
            "卖家集中度": _pick(head, "卖家集中度"),
            "品牌集中度": _pick(head, "品牌集中度"),
        }
    if new:
        out["new"] = {
            "数量": _pick(new, "数量") or _pick(new, "新品数量"),
            "月销量": _pick(new, "月销量"),
            "月销售额": _pick(new, "月销售额"),
            "平均价格": _pick(new, "平均价格"),
            "平均评分": _pick(new, "平均评分"),
            "平均评分数": _pick(new, "平均评分数"),
            "卖家占比": _pick(new, "卖家占比"),
            "品牌占比": _pick(new, "品牌占比"),
            "月销量占比": _pick(new, "月销量占比"),
        }
    return out


def _avg(total, count, fallback=None):
    if total is None or not count:
        return fallback
    return total / count


def to_metric_values(parsed):
    """把三块数据折算成基准库的 metric_id"""
    cat, head, new = parsed["category"], parsed["head"], parsed["new"]
    sample = cat.get("样本数")
    v = {}
    if cat:
        v["monthly_sales"] = cat.get("月销量")
        v["monthly_revenue"] = cat.get("月销售额")
        v["avg_price"] = cat.get("平均价格")
        v["avg_rating"] = cat.get("平均评分")
        v["avg_review_count"] = cat.get("平均评分数")
        v["avg_like_count"] = cat.get("平均点赞数")
        v["seller_count"] = cat.get("卖家数")
        v["seller_concentration"] = cat.get("卖家集中度")
        v["brand_count"] = cat.get("品牌数")
        v["brand_concentration"] = cat.get("品牌集中度")
        v["monthly_avg_sales"] = _avg(cat.get("月销量"), sample)
        v["monthly_avg_revenue"] = _avg(cat.get("月销售额"), sample)
    if head:
        n = head.get("样本数") or 30
        v["head_sales_ratio"] = head.get("头部销量占比")
        v["head_avg_sales"] = _avg(head.get("月销量"), n)
        v["head_avg_revenue"] = _avg(head.get("月销售额"), n)
        v["head_avg_price"] = head.get("平均价格")
        v["head_avg_rating"] = head.get("平均评分")
        v["head_avg_review_count"] = head.get("平均评分数")
    if new:
        n = new.get("数量")
        v["new_product_count"] = n
        v["new_sales_ratio"] = new.get("月销量占比")
        v["new_avg_sales"] = _avg(new.get("月销量"), n)
        v["new_avg_revenue"] = _avg(new.get("月销售额"), n)
        v["new_avg_price"] = new.get("平均价格")
        v["new_avg_review_count"] = new.get("平均评分数")
        v["new_avg_rating"] = new.get("平均评分")
        if sample and n:
            v["new_product_ratio"] = n / sample * 100
    return {k: x for k, x in v.items() if x is not None}


def trend_score(values):
    """趋势健康度 0-1; 没有增长率数据时返回中性 0.6 并标记"""
    growth = values.get("monthly_sales_growth")
    rev_growth = values.get("monthly_revenue_growth")
    parts = []
    for g in (growth, rev_growth):
        if g is None:
            continue
        # -30% 及以下 = 0；0% = 0.6；≥40% = 1
        parts.append(max(0.0, min(1.0, (g + 30) / 70)))
    if not parts:
        return 0.6, False
    return sum(parts) / len(parts), True


def structure_penalty(values):
    penalty, notes = 0, []
    h = values.get("head_sales_ratio")
    if h is not None and h > 60:
        penalty += 8
        notes.append(f"头部销量占比 {h:.1f}%（>60%），扣 8")
    sc = values.get("seller_concentration")
    if sc is not None and sc > 70:
        penalty += 5
        notes.append(f"卖家集中度 {sc:.1f}%（>70%），扣 5")
    nc = values.get("new_product_count")
    if nc is not None and nc < 5:
        penalty += 5
        notes.append(f"新品数量 {nc:.0f}（<5），扣 5")
    return penalty, notes


def verdict_of(score, gates):
    if gates:
        return "不建议进入（触发硬门槛）"
    if score >= 80:
        return "优先进入"
    if score >= 65:
        return "可以进入（小批量起量）"
    if score >= 50:
        return "谨慎观察（只做测款）"
    return "不建议进入"


def analyze(parsed, benchmarks, values=None):
    values = values or to_metric_values(parsed)
    base = ao.evaluate(values, benchmarks)
    trend, has_trend = trend_score(values)
    penalty, penalty_notes = structure_penalty(values)

    score = 0.75 * base["score"] * 100 + 0.25 * trend * 100 - penalty
    gates = base["triggered"]
    if gates:
        score = min(score, 45)
    score = max(0.0, min(100.0, score))

    return {
        "values": values,
        "base": base,
        "trend": trend,
        "has_trend": has_trend,
        "penalty": penalty,
        "penalty_notes": penalty_notes,
        "score": round(score, 1),
        "gates": gates,
        "verdict": verdict_of(score, gates),
    }


def report(title, parsed, res):
    v = res["values"]
    lines = [f"# 类目进入评估：{title}", ""]
    lines.append(f"**总分 {res['score']:.0f} / 100 — {res['verdict']}**")
    lines.append("")
    lines.append(f"- 指标健康度 {res['base']['score'] * 100:.1f}（权重 75%）")
    lines.append(f"- 趋势健康度 {res['trend'] * 100:.1f}（权重 25%）"
                 + ("" if res["has_trend"] else "，页面未提供增长率，按中性 60 计"))
    if res["penalty"]:
        lines.append(f"- 结构扣分 -{res['penalty']}：" + "；".join(res["penalty_notes"]))
    lines.append("")

    if res["gates"]:
        lines.append("## 硬门槛")
        lines.append("")
        for gid in res["gates"]:
            lines.append(f"- **{gid}** {ao.GATE_TEXT[gid]}")
        lines.append("")

    lines.append("## 关键指标")
    lines.append("")
    lines.append("| 指标 | 数值 | 建议区间 | 判定 |")
    lines.append("|---|---|---|---|")
    for d in res["base"]["details"]:
        m = d["metric"]
        if d["value"] is None:
            continue
        lo, hi = m["rec_min"], m["rec_max"]
        rng = "-" if lo is None and hi is None else f"{ao.fmt_value(m, lo)} ~ {ao.fmt_value(m, hi)}"
        lines.append(f"| {m['name']} | {ao.fmt_value(m, d['value'])} | {rng} | {d['status']} |")
    lines.append("")

    missing = [d["metric"]["name"] for d in res["base"]["details"] if d["value"] is None]
    if missing:
        lines.append(f"未覆盖指标（{len(missing)}）：" + "、".join(missing))
        lines.append("")

    lines.append("## 结论")
    lines.append("")
    if res["gates"]:
        lines.append("触发一票否决，无论分数多少都不建议进入；若坚持要做，只能当作测试款，"
                     "并准备 30 天内退出。")
    elif res["score"] >= 80:
        lines.append("需求规模、竞争结构和新品通道都成立，可以按正常节奏备货并投放。")
    elif res["score"] >= 65:
        lines.append("整体可做，但存在短板；建议 2-3 个 SKU、小批量起量，30 天回看新品销量占比。")
    elif res["score"] >= 50:
        lines.append("只有局部机会，适合低成本测款；不建议压库存。")
    else:
        lines.append("池子、竞争或新品通道至少有一项不成立，换相邻类目更划算。")
    return "\n".join(lines)


def collect_api_values(payload):
    """从接口 JSON 里递归收集能映射到基准库的字段(增长率在文本里没有, 只能靠接口)。"""
    extra = {"newNum": "new_product_count", "newProductNum": "new_product_count"}
    found, stack = {}, [payload]
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ao.SHOPDORA_FIELDS and isinstance(v, (int, float, str)):
                    mid, divisor = ao.SHOPDORA_FIELDS[k]
                    try:
                        found.setdefault(mid, float(v) / divisor)
                    except (TypeError, ValueError):
                        pass
                elif k in extra and isinstance(v, (int, float)):
                    found.setdefault(extra[k], float(v))
                else:
                    stack.append(v)
        elif isinstance(obj, list):
            stack.extend(obj)
    return found


def load_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser(description="对 ShopDora 类目详情页做 0-100 进入评分")
    ap.add_argument("--text", default=None, help="详情页文本 page.txt")
    ap.add_argument("--json", default=None, help="详情页接口 JSON")
    ap.add_argument("--title", default="类目详情")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if not args.text and not args.json:
        ap.error("需要 --text 或 --json")

    benchmarks = ao.load_benchmarks(args.db)
    parsed = {"category": {}, "head": {}, "new": {}, "trend": {}}
    values = {}
    if args.text:
        parsed = parse_text(load_text(args.text))
        values = to_metric_values(parsed)
    if args.json:
        with open(args.json, encoding="utf-8") as f:
            payload = json.load(f)
        api_values = collect_api_values(payload)
        if not values:
            # 只有接口时, 用中文标签再兜一层(部分接口会把文案一起返回)
            parsed = parse_text(json.dumps(payload, ensure_ascii=False))
            values = to_metric_values(parsed)
        for k, v in api_values.items():
            values.setdefault(k, v)
        if not values:
            print("[失败] 接口 JSON 里没找到可识别的指标；建议改用 --text page.txt")
            return 2

    res = analyze(parsed, benchmarks, values)
    text = report(args.title, parsed, res)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"[OK] 报告 -> {args.out}")
        print(f"     总分 {res['score']:.0f}/100 — {res['verdict']}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
