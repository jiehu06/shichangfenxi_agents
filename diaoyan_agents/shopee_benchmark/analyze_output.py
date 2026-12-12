# -*- coding: utf-8 -*-
"""
analyze_output.py
把 ShopDora 的类目输出（result.csv / result.json / 手工数值）逐指标对照基准库，
给出一票否决结论、加权得分和投入建议。

输入三选一:
    --csv  <result.csv>  --cate 100417        按 cateId 取一行
    --csv  <result.csv>  --name 袜子          按类目名取一行
    --csv  <result.csv>  --all --top 20       批量打分并排名
    --json <values.json>                      {指标名: 数值}，已是显示口径(R$/%)

输出:
    默认打印 Markdown 报告; --out 写文件; --batch-out 写批量排名 CSV

用法:
    python analyze_output.py --csv out/result.csv --cate 100417
    python analyze_output.py --csv out/result.csv --all --top 20 --out ranking.md
    python analyze_output.py --json socks.json
"""
import argparse
import csv
import json
import os
import sqlite3
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "shopee_benchmark.db")

# ShopDora 接口字段 -> (指标ID, 除数)
# 接口里的金额/比率是放大过的: 金额 ×100,000、百分比 ×100、星级 ×10。
# productNumRatio 的语义没有官方说明, 这里按"新品数量占比"处理并标注。
SHOPDORA_FIELDS = {
    "sales": ("monthly_sales", 1),
    "salesGrowthRate": ("monthly_sales_growth", 100),
    "avgMonthSales": ("monthly_avg_sales", 1),
    "salesAmount": ("monthly_revenue", 100000),
    "salesAmountGrowthRate": ("monthly_revenue_growth", 100),
    "avgMonthSalesAmount": ("monthly_avg_revenue", 100000),
    "avgPrice": ("avg_price", 100000),
    "avgRate": ("avg_rating", 10),
    "avgCommentNum": ("avg_review_count", 1),
    "avgLikeNum": ("avg_like_count", 1),
    "productNumGrowthRate": ("product_growth", 100),
    "shopNum": ("seller_count", 1),
    "shopConcentration": ("seller_concentration", 100),
    "brandNum": ("brand_count", 1),
    "brandConcentration": ("brand_concentration", 100),
    "crossBorderShopNumRatio": ("cross_border_ratio", 100),
    "topSalesPercent": ("head_sales_ratio", 100),
    "topAvgMonthSales": ("head_avg_sales", 1),
    "topAvgMonthSalesAmount": ("head_avg_revenue", 100000),
    "topAvgPrice": ("head_avg_price", 100000),
    "newSalesPercent": ("new_sales_ratio", 100),
    "newAvgMonthSales": ("new_avg_sales", 1),
    "newAvgMonthSalesAmount": ("new_avg_revenue", 100000),
    "newAvgPrice": ("new_avg_price", 100000),
}
# 说明: 列表接口没有"新品数量/头部平均星级/头部平均评分数"等字段, 这些指标会显示为缺失。

GROUP_WEIGHTS = {"需求指标": 0.40, "竞争指标": 0.30, "波动指标": 0.30}


def load_benchmarks(db_path):
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT m.metric_id, m.group_cn, m.name_cn, m.unit, m.rec_min, m.rec_max, "
            "       m.warning, m.value_rule, "
            "       cv.expected_low, cv.expected_high "
            "FROM metrics m LEFT JOIN category_values cv "
            "  ON cv.metric_id = m.metric_id AND cv.category_id = 'five_toe_socks' "
            "ORDER BY m.sort_order"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for mid, group, name, unit, rmin, rmax, warning, rule, elo, ehi in rows:
        out.append({"metric_id": mid, "group": group, "name": name, "unit": unit,
                    "rec_min": rmin, "rec_max": rmax, "warning": warning, "rule": rule,
                    "exp_min": elo, "exp_max": ehi})
    return out


def values_from_shopdora(row):
    """把一行 ShopDora 输出换算成 {metric_id: 显示值}"""
    values = {}
    for field, (mid, divisor) in SHOPDORA_FIELDS.items():
        raw = row.get(field)
        if raw in (None, "", "-"):
            continue
        try:
            values[mid] = float(raw) / divisor
        except (TypeError, ValueError):
            continue
    return values


def values_from_json(obj):
    """{指标名 或 metric_id: 数值} -> {metric_id: 值}"""
    by_name, by_id = {}, {}
    for k, v in obj.items():
        (by_id if k in by_id_all() else by_name)[k] = v
    name_map = {m["name"]: m["metric_id"] for m in load_benchmarks(DEFAULT_DB)}
    values = {mid: float(v) for mid, v in by_id.items()}
    for name, v in by_name.items():
        if name in name_map:
            values[name_map[name]] = float(v)
    return values


_IDS = None


def by_id_all():
    global _IDS
    if _IDS is None:
        _IDS = {m["metric_id"] for m in load_benchmarks(DEFAULT_DB)}
    return _IDS


def classify(value, lo, hi):
    if value is None:
        return "无数据"
    if lo is not None and value < lo:
        return "偏低"
    if hi is not None and value > hi:
        return "偏高"
    if lo is None and hi is None:
        return "无基准"
    return "健康"


def deviation(value, lo, hi):
    if value is None or (lo is None and hi is None):
        return "-"
    if lo is not None and value < lo:
        base = abs(lo) if lo else 1
        return f"低于下限 {(lo - value) / base * 100:.0f}%"
    if hi is not None and value > hi:
        base = abs(hi) if hi else 1
        return f"高于上限 {(value - hi) / base * 100:.0f}%"
    return "区间内"


def metric_score(value, lo, hi):
    """区间内=1; 越界按偏离该端点的比例扣分(最低 0)"""
    if value is None or (lo is None and hi is None):
        return None
    if lo is not None and value < lo:
        base = abs(lo) if lo else 1
        return max(0.0, 1 - (lo - value) / base)
    if hi is not None and value > hi:
        base = abs(hi) if hi else 1
        return max(0.0, 1 - (value - hi) / base)
    return 1.0


def fmt_value(metric, value):
    if value is None:
        return "-"
    unit = metric["unit"]
    if unit == "R$":
        return f"R$ {value:,.2f}"
    if unit == "%":
        return f"{value:,.2f}%"
    if unit == "星":
        return f"{value:.1f}"
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}"


def evaluate(values, benchmarks):
    """逐指标判定 + 缺口 + 否决 + 得分"""
    details = []
    groups = {}
    for m in benchmarks:
        v = values.get(m["metric_id"])
        status = classify(v, m["rec_min"], m["rec_max"])
        s = metric_score(v, m["rec_min"], m["rec_max"])
        details.append({
            "metric": m, "value": v, "status": status,
            "deviation": deviation(v, m["rec_min"], m["rec_max"]),
            "score": s,
        })
        if s is not None:
            groups.setdefault(m["group"], []).append(s)

    weighted, weight_sum = 0.0, 0.0
    for group, scores in groups.items():
        w = GROUP_WEIGHTS.get(group, 0.25)
        weighted += (sum(scores) / len(scores)) * w
        weight_sum += w
    score = weighted / weight_sum if weight_sum else 0.0

    gates = evaluate_gates(values)
    triggered = [gid for gid, hit in gates.items() if hit]
    covered = sum(1 for d in details if d["value"] is not None)

    if triggered:
        verdict = "放弃"
    elif score >= 0.75:
        verdict = "值得投入"
    elif score >= 0.55:
        verdict = "可测款"
    else:
        verdict = "不建议"

    return {
        "details": details,
        "score": score,
        "gates": gates,
        "triggered": triggered,
        "coverage": covered,
        "total": len(details),
        "verdict": verdict,
    }


def evaluate_gates(values):
    get = lambda k: values.get(k)  # noqa: E731
    return {
        "G1": get("monthly_revenue") is not None and get("monthly_revenue") < 100000,
        "G2": get("head_sales_ratio") is not None and get("head_sales_ratio") > 95,
        "G3": get("new_sales_ratio") is not None and get("new_sales_ratio") < 1,
        "G4": (get("head_avg_review_count") is not None and get("head_avg_review_count") > 800
               and get("new_avg_review_count") is not None and get("new_avg_review_count") > 150),
        "G5": get("avg_price") is not None and (get("avg_price") < 10 or get("avg_price") > 150),
        "G6": get("avg_rating") is not None and get("avg_rating") < 4.2,
    }


GATE_TEXT = {
    "G1": "类目月销售额 < R$100,000（池子养不活投入）",
    "G2": "头部销量占比 > 95%（头部垄断，新链接没自然流量）",
    "G3": "新品销量占比 < 1%（新品拿不到量）",
    "G4": "头部平均评分数 > 800 且 新品平均评分数 > 150（评论门槛已形成）",
    "G5": "平均价格 < R$10 或 > R$150（价格带不成立）",
    "G6": "平均星级 < 4.2（品类性质量问题）",
}

VERDICT_TEXT = {
    "值得投入": "各项指标基本落在基准区间内，可以小批量起量并加密监控。",
    "可测款": "没有硬伤，但有明显短板；建议 2-3 个 SKU、小批量试水，30 天后回看。",
    "不建议": "多项指标偏离基准，投入产出比不划算，建议换相邻类目。",
    "放弃": "触发一票否决，直接放弃，不要用广告去赌。",
}


def report_markdown(title, values, result):
    lines = [f"# 类目投入评估：{title}", ""]
    triggered = result["triggered"]
    note = "（指标层面健康，但触发硬门槛）" if triggered else ""
    lines.append(f"**结论：{result['verdict']}**　加权得分 {result['score'] * 100:.1f}/100{note}　"
                 f"数据覆盖 {result['coverage']}/{result['total']} 项")
    lines.append("")
    lines.append(f"> {VERDICT_TEXT[result['verdict']]}")
    lines.append("")

    if triggered:
        lines.append("## 一票否决")
        lines.append("")
        for gid in triggered:
            lines.append(f"- **{gid}** {GATE_TEXT[gid]}")
        lines.append("")

    lines.append("## 指标明细")
    lines.append("")
    lines.append("| 分组 | 指标 | 数值 | 建议区间 | 判定 | 偏离 |")
    lines.append("|---|---|---|---|---|---|")
    for d in result["details"]:
        m = d["metric"]
        lo, hi = m["rec_min"], m["rec_max"]
        rng = "-" if lo is None and hi is None else f"{fmt_value(m, lo)} ~ {fmt_value(m, hi)}"
        lines.append(f"| {m['group']} | {m['name']} | {fmt_value(m, d['value'])} | {rng} "
                     f"| {d['status']} | {d['deviation']} |")
    lines.append("")

    weak = [d for d in result["details"]
            if d["score"] is not None and d["score"] < 1]
    weak.sort(key=lambda d: d["score"])
    if weak:
        lines.append("## 主要短板")
        lines.append("")
        for d in weak[:3]:
            lines.append(f"- {d['metric']['name']}：{fmt_value(d['metric'], d['value'])}，"
                         f"{d['deviation']}，得分 {d['score'] * 100:.0f}")
        lines.append("")

    missing = [d["metric"]["name"] for d in result["details"] if d["value"] is None]
    if missing:
        lines.append(f"## 缺失指标（{len(missing)}）")
        lines.append("")
        lines.append("、".join(missing))
        lines.append("")

    return "\n".join(lines)


def load_rows(path):
    if path.endswith(".json"):
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
        rows = payload.get("list") if isinstance(payload, dict) else payload
        return rows or []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def pick_row(rows, cate=None, name=None):
    for row in rows:
        if cate and str(row.get("cateId")) == str(cate):
            return row
        if name and name in str(row.get("cateChName", "")):
            return row
    return None


def row_title(row):
    return f"{row.get('cateChName') or row.get('cateName')}（{row.get('cateId')}）"


def main():
    ap = argparse.ArgumentParser(description="按基准库评估 ShopDora 类目输出，给出投入建议")
    ap.add_argument("--csv", default=None, help="ShopDora result.csv 或 result.json")
    ap.add_argument("--json", default=None, help="{指标名: 数值} JSON（显示口径）")
    ap.add_argument("--cate", default=None, help="按 cateId 取一行")
    ap.add_argument("--name", default=None, help="按类目名取一行")
    ap.add_argument("--all", action="store_true", help="批量评估所有行")
    ap.add_argument("--top", type=int, default=10, help="批量时只看前 N 名")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--out", default=None, help="Markdown 报告输出路径")
    ap.add_argument("--batch-out", default=None, help="批量排名 CSV 输出路径")
    args = ap.parse_args()

    benchmarks = load_benchmarks(args.db)

    if args.json:
        with open(args.json, encoding="utf-8") as f:
            values = values_from_json(json.load(f))
        result = evaluate(values, benchmarks)
        text = report_markdown(os.path.basename(args.json), values, result)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
            print(f"[OK] 报告 -> {args.out}")
        else:
            print(text)
        return 0

    if not args.csv:
        ap.error("需要 --csv 或 --json")

    rows = load_rows(args.csv)
    if not rows:
        print("[失败] 输入里没有数据行")
        return 2

    if args.all:
        scored = []
        for row in rows:
            values = values_from_shopdora(row)
            res = evaluate(values, benchmarks)
            scored.append({
                "cateId": row.get("cateId"),
                "类目": row.get("cateChName") or row.get("cateName"),
                "得分": round(res["score"] * 100, 1),
                "结论": res["verdict"],
                "硬门槛": "通过" if not res["triggered"] else "触发:" + ",".join(res["triggered"]),
                "覆盖": f"{res['coverage']}/{res['total']}",
            })
        # 先看有没有过硬门槛, 再比得分
        passed_all = sum(1 for x in scored if x["硬门槛"] == "通过")
        scored.sort(key=lambda x: (x["硬门槛"] != "通过", -x["得分"]))
        scored = scored[: args.top]
        if args.batch_out:
            with open(args.batch_out, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(scored[0].keys()))
                w.writeheader()
                w.writerows(scored)
            print(f"[OK] 批量排名 -> {args.batch_out}")
        print(f"{'排名':<4}{'类目':<18}{'得分':<8}{'结论':<10}{'硬门槛'}")
        for i, s in enumerate(scored, start=1):
            print(f"{i:<4}{s['类目']:<18}{s['得分']:<8}{s['结论']:<10}{s['硬门槛']}")
        print(f"\n共评估 {len(rows)} 个类目, 过硬门槛 {passed_all} 个; 上表为前 {len(scored)} 名")
        return 0

    row = pick_row(rows, args.cate, args.name)
    if not row:
        print(f"[失败] 没找到类目（cate={args.cate} name={args.name}）")
        return 2
    values = values_from_shopdora(row)
    result = evaluate(values, benchmarks)
    text = report_markdown(row_title(row), values, result)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"[OK] 报告 -> {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
