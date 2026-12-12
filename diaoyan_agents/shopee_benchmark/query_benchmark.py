# -*- coding: utf-8 -*-
"""
query_benchmark.py
查询 / 录入类目基准数据。

用法:
    python query_benchmark.py                       # 打印全部指标
    python query_benchmark.py --group 需求指标       # 只看某一组
    python query_benchmark.py --set monthly_sales=5000 --set avg_price=39.9
    python query_benchmark.py --gates               # 用已录入的实际值跑一票否决
"""
import argparse
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import build_benchmark as bb  # noqa: E402


def _fmt(value, unit):
    if value is None:
        return "-"
    text = f"{value:g}"
    if unit == "R$":
        return f"R${text}"
    if unit == "%":
        return f"{text}%"
    return text


def _range(lo, hi, unit):
    if lo is None and hi is None:
        return "不限"
    return f"{_fmt(lo, unit)} ~ {_fmt(hi, unit)}"


def print_report(rows, group=None):
    current = None
    for r in rows:
        if group and r["分组"] != group:
            continue
        if r["分组"] != current:
            current = r["分组"]
            print(f"\n=== {current} ===")
            print(f"{'指标':<12}{'建议区间':<24}{'五指袜预判':<24}{'实际':<12}{'状态'}")
        rule = f"  (规则: {r['判定规则']})" if r["判定规则"] else ""
        print(f"{r['指标']:<12}{_range(r['建议下限'], r['建议上限'], r['单位']):<24}"
              f"{_range(r['预判下限'], r['预判上限'], r['单位']):<24}"
              f"{_fmt(r['实际值'], r['单位']):<12}{r['状态']}{rule}")


def main():
    ap = argparse.ArgumentParser(description="查询 Shopee 类目基准数据")
    ap.add_argument("--db", default=bb.DEFAULT_DB)
    ap.add_argument("--group", choices=["需求指标", "竞争指标", "波动指标"])
    ap.add_argument("--set", action="append", default=[],
                    metavar="指标ID=值", help="录入工具实测值, 可重复")
    ap.add_argument("--gates", action="store_true", help="评估一票否决项")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"数据库不存在: {args.db}\n请先运行 python build_benchmark.py")
        return 1

    for item in args.set:
        if "=" not in item:
            print(f"[跳过] 参数格式应为 指标ID=值 : {item}")
            continue
        key, raw = item.split("=", 1)
        try:
            bb.set_actual(args.db, key.strip(), float(raw))
            print(f"[OK] {key.strip()} = {raw}")
        except (KeyError, ValueError) as e:
            print(f"[失败] {item}: {e}")

    rows = bb.load_report(args.db)
    print(f"类目: 五指袜 | 站点: Shopee 巴西站 | 货币: R$ | 头部: 月销量前30 | 新品: 30天内")
    print_report(rows, args.group)

    if args.gates:
        values = {r["指标ID"]: r["实际值"] for r in rows if r["实际值"] is not None}
        if len(values) < 7:
            print(f"\n一票否决: 数据不足({len(values)}/7 项关键指标), 请先用 --set 录入")
        else:
            result = bb.evaluate_gates(values)
            print("\n=== 一票否决检查 ===")
            for gid, hit in sorted(result.items()):
                print(f"  {gid}: {'❌ 触发(放弃)' if hit else '✅ 通过'}")
            print("结论: " + ("放弃" if any(result.values()) else "继续看加权得分"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
