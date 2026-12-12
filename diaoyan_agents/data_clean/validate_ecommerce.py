# -*- coding: utf-8 -*-
"""
validate_ecommerce.py
清洗结果校验：主键完整性 / 外键一致性 / 输出格式契约 / 业务规则。

校验分级:
    FAIL : 结构性问题(主键为空/重复、外键悬空、时间/金额格式破坏、值域越界、退款超支付)
           出现即说明清洗结果不可直接用于下游建模, 退出码为 1。
    WARN : 业务一致性提示(支付金额与订单实付不一致、状态与时间不一致等),
           可能源于上游缺失值填充, 需人工确认。
    INFO : 计数型信息(被规则修正过的异常条数), 只做留痕。

用法:
    python validate_ecommerce.py
    python validate_ecommerce.py --dir <清洗输出目录>
    python validate_ecommerce.py --dir data/cleaned --report <报告路径>
"""
import argparse
import os
import re
import sys

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TODAY = pd.Timestamp.now().normalize()

TABLES = ["users", "products", "orders", "behaviors", "reviews", "payments", "logistics", "merchants"]
KEYS = {
    "users": ["user_id"], "products": ["product_id"], "orders": ["order_id"],
    "behaviors": ["user_id", "product_id"], "reviews": ["review_id"],
    "payments": ["payment_id"], "logistics": ["logistics_id"], "merchants": ["merchant_id"],
}
# 行为表没有唯一主键, 同一用户对同一商品的多次行为是合法的, 只要求非空
UNIQUE_KEY_TABLES = ["users", "products", "orders", "reviews", "payments", "logistics", "merchants"]

TIME_COLUMNS = {
    "users": ["register_time"],
    "orders": ["order_time", "pay_time", "ship_time", "receive_time"],
    "behaviors": ["behavior_time"],
    "reviews": ["review_time"],
    "payments": ["pay_time"],
    "logistics": ["ship_time", "sign_time"],
    "merchants": ["open_time"],
}
MONEY_COLUMNS = {
    "products": {"price": 2},
    "orders": {"origin_price": 2, "pay_price": 2},
    "payments": {"pay_amount": 2, "refund_amount": 2},
    "merchants": {"store_rating": 2, "return_rate": 4},
}
FKS = [
    ("orders", "user_id", "users", "user_id"),
    ("orders", "product_id", "products", "product_id"),
    ("reviews", "order_id", "orders", "order_id"),
    ("reviews", "user_id", "users", "user_id"),
    ("reviews", "product_id", "products", "product_id"),
    ("payments", "order_id", "orders", "order_id"),
    ("logistics", "order_id", "orders", "order_id"),
]
TIME_FMT = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")


def load_tables(out_dir):
    """按字符串读取, 保证格式契约(小数位/时间格式)可被精确校验"""
    dfs = {}
    for name in TABLES:
        path = os.path.join(out_dir, f"{name}.csv")
        if os.path.exists(path):
            dfs[name] = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    return dfs


def _result(check, severity, total, failed, detail=""):
    status = "PASS" if failed == 0 else severity
    return {"check": check, "severity": severity, "status": status,
            "total": int(total), "failed": int(failed), "detail": detail}


def _examples(df, mask, col=None, k=3):
    hit = df[mask]
    if hit.empty:
        return ""
    if col and col in hit.columns:
        vals = [str(v) for v in hit[col].head(k).tolist()]
    else:
        vals = [str(i) for i in hit.index[:k].tolist()]
    return "示例: " + ", ".join(vals)


def _check_keys(dfs):
    out = []
    for name, df in dfs.items():
        keys = KEYS[name]
        absent = [k for k in keys if k not in df.columns]
        if absent:
            out.append(_result(f"{name}.主键列存在", "FAIL", 1, 1, f"缺少列 {absent}"))
            continue
        nulls = df[keys].isna().any(axis=1)
        out.append(_result(f"{name}.主键非空", "FAIL", len(df), int(nulls.sum()),
                           _examples(df, nulls, keys[0])))
        if name in UNIQUE_KEY_TABLES:
            dup = df.duplicated(subset=keys, keep=False)
            out.append(_result(f"{name}.主键唯一", "FAIL", len(df), int(dup.sum()),
                               _examples(df, dup, keys[0])))
    return out


def _check_formats(dfs):
    out = []
    for name, cols in TIME_COLUMNS.items():
        df = dfs.get(name)
        if df is None:
            continue
        for col in cols:
            if col not in df.columns:
                out.append(_result(f"{name}.{col} 列存在", "FAIL", 1, 1, "缺少时间列"))
                continue
            vals = df[col].dropna()
            bad = ~vals.str.fullmatch(TIME_FMT)
            out.append(_result(f"{name}.{col} 时间格式", "FAIL", len(vals), int(bad.sum()),
                               _examples(df.loc[vals.index], bad, col)))
    for name, cols in MONEY_COLUMNS.items():
        df = dfs.get(name)
        if df is None:
            continue
        for col, decimals in cols.items():
            if col not in df.columns:
                continue
            vals = df[col].dropna()
            pat = re.compile(r"-?\d+\.\d{%d}" % decimals)
            bad = ~vals.str.fullmatch(pat)
            out.append(_result(f"{name}.{col} {decimals}位小数", "FAIL", len(vals), int(bad.sum()),
                               _examples(df.loc[vals.index], bad, col)))
    return out


def _check_future(dfs):
    out = []
    for name, cols in TIME_COLUMNS.items():
        df = dfs.get(name)
        if df is None:
            continue
        for col in cols:
            if col not in df.columns:
                continue
            ts = pd.to_datetime(df[col], errors="coerce")
            bad = ts.notna() & (ts > TODAY)
            out.append(_result(f"{name}.{col} 无未来时间", "FAIL", int(ts.notna().sum()),
                               int(bad.sum()), _examples(df, bad, col)))
    return out


def _check_fks(dfs):
    out = []
    for child, col, parent, pcol in FKS:
        cdf, pdf = dfs.get(child), dfs.get(parent)
        if cdf is None or pdf is None or col not in cdf.columns or pcol not in pdf.columns:
            continue
        orphan = cdf[col].notna() & ~cdf[col].isin(pdf[pcol].dropna())
        out.append(_result(f"{child}.{col} -> {parent}.{pcol}", "FAIL", len(cdf),
                           int(orphan.sum()), _examples(cdf, orphan, col)))
    return out


def _check_orders(dfs):
    out = []
    o = dfs.get("orders")
    if o is None:
        return out
    pay = pd.to_datetime(o["pay_time"], errors="coerce")
    ship = pd.to_datetime(o["ship_time"], errors="coerce")
    recv = pd.to_datetime(o["receive_time"], errors="coerce")
    derived = pd.Series(
        np.select([pay.isna(), ship.isna(), recv.isna()],
                  ["待付款", "已支付", "已发货"], default="已完成"),
        index=o.index,
    )
    live = o["status"] != "已取消"
    bad = live & (o["status"] != derived)
    out.append(_result("orders.状态与时间一致", "FAIL", int(live.sum()), int(bad.sum()),
                       _examples(o, bad, "order_id")))

    # 金额一致性: 支付表按订单汇总后应等于订单实付(允许 1 分钱误差)
    p = dfs.get("payments")
    if p is not None and "pay_amount" in p.columns:
        amt = pd.to_numeric(p["pay_amount"], errors="coerce")
        grouped = amt.groupby(p["order_id"]).sum(min_count=1)
        price = pd.to_numeric(o.set_index("order_id")["pay_price"], errors="coerce")
        common = grouped.index.intersection(price.index)
        diff = (grouped.loc[common] - price.loc[common]).abs()
        bad_ids = diff[diff > 0.011].index
        out.append(_result("payments.金额与订单实付一致", "WARN", len(common), len(bad_ids),
                           "示例: " + ", ".join(map(str, bad_ids[:3])) if len(bad_ids) else ""))
    return out


def _check_payments(dfs):
    out = []
    p = dfs.get("payments")
    if p is None:
        return out
    pay = pd.to_numeric(p["pay_amount"], errors="coerce")
    refund = pd.to_numeric(p["refund_amount"], errors="coerce").fillna(0)
    over = refund > pay + 0.001
    out.append(_result("payments.退款不超过支付", "FAIL", len(p), int(over.sum()),
                       _examples(p, over, "payment_id")))
    out.append(_result("payments.支付金额为正", "FAIL", len(p), int((pay <= 0).sum()),
                       _examples(p, pay <= 0, "payment_id")))
    out.append(_result("payments.退款金额非负", "FAIL", len(p), int((refund < 0).sum()),
                       _examples(p, refund < 0, "payment_id")))
    if "refund_anomaly" in p.columns:
        n = int((pd.to_numeric(p["refund_anomaly"], errors="coerce").fillna(0) > 0).sum())
        out.append(_result("payments.退款超支付被标记(refund_anomaly)", "INFO", len(p), n))
    return out


def _check_logistics(dfs):
    out = []
    df = dfs.get("logistics")
    if df is None:
        return out
    ship = pd.to_datetime(df["ship_time"], errors="coerce")
    sign = pd.to_datetime(df["sign_time"], errors="coerce")
    bad = ship.notna() & sign.notna() & (sign < ship)
    out.append(_result("logistics.签收不早于发货", "FAIL", len(df), int(bad.sum()),
                       _examples(df, bad, "logistics_id")))
    return out


def _check_ranges(dfs):
    out = []
    o = dfs.get("orders")
    if o is not None:
        qty = pd.to_numeric(o["quantity"], errors="coerce")
        price = pd.to_numeric(o["pay_price"], errors="coerce")
        out.append(_result("orders.数量>=1", "FAIL", len(o), int((qty < 1).sum()),
                           _examples(o, qty < 1, "order_id")))
        out.append(_result("orders.实付金额>0", "FAIL", len(o), int((price <= 0).sum()),
                           _examples(o, price <= 0, "order_id")))
    pr = dfs.get("products")
    if pr is not None:
        price = pd.to_numeric(pr["price"], errors="coerce")
        out.append(_result("products.价格>0", "FAIL", len(pr), int((price <= 0).sum()),
                           _examples(pr, price <= 0, "product_id")))
    rv = dfs.get("reviews")
    if rv is not None:
        rating = pd.to_numeric(rv["rating"], errors="coerce")
        bad = ~rating.between(1, 5)
        out.append(_result("reviews.评分在1-5", "FAIL", len(rv), int(bad.sum()),
                           _examples(rv, bad, "review_id")))
        if "rating_text_conflict" in rv.columns:
            n = int((pd.to_numeric(rv["rating_text_conflict"], errors="coerce").fillna(0) > 0).sum())
            out.append(_result("reviews.低分好评冲突被标记", "INFO", len(rv), n))
    me = dfs.get("merchants")
    if me is not None:
        rr = pd.to_numeric(me["return_rate"], errors="coerce")
        bad = ~rr.between(0, 1)
        out.append(_result("merchants.退货率在0-1", "FAIL", len(me), int(bad.sum()),
                           _examples(me, bad, "merchant_id")))
        sr = pd.to_numeric(me["store_rating"], errors="coerce")
        bad = ~sr.between(0, 5)
        out.append(_result("merchants.评分在0-5", "FAIL", len(me), int(bad.sum()),
                           _examples(me, bad, "merchant_id")))
    re_ = dfs.get("orders")
    if re_ is not None and "price_conflict" in re_.columns:
        n = int((pd.to_numeric(re_["price_conflict"], errors="coerce").fillna(0) > 0).sum())
        out.append(_result("orders.实付高于原价被标记(price_conflict)", "INFO", len(re_), n))
    return out


def validate_all(out_dir):
    """返回校验结果列表(dict); 空目录返回一条 FAIL"""
    dfs = load_tables(out_dir)
    if "orders" not in dfs:
        return [_result("数据完整性", "FAIL", 1, 1, f"{out_dir} 缺少 orders.csv")]
    results = []
    results += _check_keys(dfs)
    results += _check_fks(dfs)
    results += _check_formats(dfs)
    results += _check_future(dfs)
    results += _check_orders(dfs)
    results += _check_payments(dfs)
    results += _check_logistics(dfs)
    results += _check_ranges(dfs)
    return results


def write_report(results, out_dir):
    fails = [x for x in results if x["status"] == "FAIL"]
    warns = [x for x in results if x["status"] == "WARN"]
    infos = [x for x in results if x["status"] == "INFO"]
    passes = [x for x in results if x["status"] == "PASS"]

    lines = ["=" * 62, "                电商数据一致性校验报告", "=" * 62]
    lines.append(f"校验目录 : {out_dir}")
    lines.append(f"校验时间 : {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}")
    lines.append(f"结果汇总 : 共 {len(results)} 项 | PASS {len(passes)} | "
                 f"FAIL {len(fails)} | WARN {len(warns)} | INFO {len(infos)}")
    for title, group in (("FAIL 结构性问题", fails), ("WARN 业务一致性提示", warns),
                         ("INFO 规则修正留痕", infos)):
        if not group:
            continue
        lines.append("")
        lines.append(f"【{title}】")
        for x in group:
            lines.append(f"  [{x['status']}] {x['check']}  ({x['failed']}/{x['total']})")
            if x["detail"]:
                lines.append(f"          {x['detail']}")
    if passes:
        lines.append("")
        lines.append(f"【PASS 通过项】共 {len(passes)} 项")
        for x in passes:
            lines.append(f"  [PASS] {x['check']}  ({x['total']} 条)")
    path = os.path.join(out_dir, "validation_report.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def main():
    ap = argparse.ArgumentParser(description="校验清洗结果的主键/外键/格式/业务规则")
    ap.add_argument("--dir", default=os.path.join(BASE_DIR, "data", "cleaned"), help="清洗输出目录")
    ap.add_argument("--report", default=None, help="报告输出路径(默认写到被校验目录)")
    args = ap.parse_args()
    out_dir = args.dir if os.path.isabs(args.dir) else os.path.join(BASE_DIR, args.dir)

    results = validate_all(out_dir)
    if args.report:
        report_dir, report_name = os.path.split(os.path.abspath(args.report))
        os.makedirs(report_dir, exist_ok=True)
        lines = []
        for x in results:
            lines.append(f"[{x['status']}] {x['check']} ({x['failed']}/{x['total']}) {x['detail']}")
        with open(os.path.join(report_dir, report_name), "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        path = os.path.join(report_dir, report_name)
    else:
        path = write_report(results, out_dir)

    for x in results:
        if x["status"] != "PASS":
            print(f"  [{x['status']}] {x['check']}  ({x['failed']}/{x['total']})  {x['detail']}")
    fails = sum(1 for x in results if x["status"] == "FAIL")
    print(f"\n校验完成: 共 {len(results)} 项, FAIL {fails} 项")
    print(f"  报告 : {path}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
