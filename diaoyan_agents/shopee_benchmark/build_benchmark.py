# -*- coding: utf-8 -*-
"""
build_benchmark.py
把「Shopee 五指袜类目是否值得进入」的指标基准数据落库。

产物:
    data/shopee_benchmark.db       SQLite 数据库(4 张表 + 1 个视图)
    data/metrics.csv               指标字典(31 个指标的建议区间/警戒线)
    data/category_values.csv       五指袜预判值 + 待填的实际值
    data/gates.csv                 一票否决规则

用法:
    python build_benchmark.py
    python build_benchmark.py --db <路径> --csv-dir <目录>

设计说明:
    - metrics          指标定义: 分组/单位/建议区间/警戒线, 与工具表单一一对应
    - categories       被评估的类目及其口径(站点、头部口径、新品窗口)
    - category_values  某类目在各指标上的预判区间与实际读数(actual_value 留空待填)
    - gates            一票否决规则
    - v_category_report 指标 + 建议区间 + 预判区间 + 实际值 + 判定 的宽表视图
"""
import argparse
import csv
import os
import sqlite3
import sys
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "data", "shopee_benchmark.db")
DEFAULT_CSV_DIR = os.path.join(BASE_DIR, "data")

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE categories (
    category_id     TEXT PRIMARY KEY,
    name_cn         TEXT NOT NULL,
    name_local      TEXT,
    site            TEXT NOT NULL,
    currency        TEXT NOT NULL,
    head_basis      INTEGER NOT NULL,          -- 头部口径: 月销量前 N
    new_window_days INTEGER NOT NULL,          -- 新品定义: N 天内上架
    note            TEXT,
    updated_at      TEXT NOT NULL
);

CREATE TABLE metrics (
    metric_id   TEXT PRIMARY KEY,
    group_cn    TEXT NOT NULL,                 -- 需求指标 / 竞争指标 / 波动指标
    name_cn     TEXT NOT NULL,
    unit        TEXT NOT NULL,                 -- 件 / 个 / % / R$ / 星 / 枚举
    rec_min     REAL,
    rec_max     REAL,
    warning     TEXT,                          -- 警戒线说明
    value_rule  TEXT,                          -- 无法用固定区间表达时的判定规则
    sort_order  INTEGER NOT NULL,
    CHECK (rec_min IS NULL OR rec_max IS NULL OR rec_min <= rec_max)
);

CREATE TABLE category_values (
    category_id   TEXT NOT NULL,
    metric_id     TEXT NOT NULL,
    expected_low  REAL,                        -- 五指袜量级预判(假设, 待工具核对)
    expected_high REAL,
    actual_value  REAL,                        -- 工具实测值, 待填
    status        TEXT NOT NULL DEFAULT '待填',
    note          TEXT,
    PRIMARY KEY (category_id, metric_id),
    FOREIGN KEY (category_id) REFERENCES categories(category_id),
    FOREIGN KEY (metric_id) REFERENCES metrics(metric_id),
    CHECK (expected_low IS NULL OR expected_high IS NULL OR expected_low <= expected_high)
);

CREATE TABLE gates (
    gate_id    TEXT PRIMARY KEY,
    rule_cn    TEXT NOT NULL,
    expression TEXT NOT NULL,                  -- 可判定的表达式(文档用途)
    metrics    TEXT NOT NULL,                  -- 涉及的指标 id, 逗号分隔
    reason     TEXT
);

CREATE VIEW v_category_report AS
SELECT
    m.group_cn                       AS "分组",
    m.sort_order                     AS "序号",
    m.metric_id                      AS "指标ID",
    m.name_cn                        AS "指标",
    m.unit                           AS "单位",
    m.rec_min                        AS "建议下限",
    m.rec_max                        AS "建议上限",
    cv.expected_low                  AS "预判下限",
    cv.expected_high                 AS "预判上限",
    cv.actual_value                  AS "实际值",
    cv.status                        AS "状态",
    m.warning                        AS "警戒线",
    COALESCE(m.value_rule, '')       AS "判定规则"
FROM metrics m
LEFT JOIN category_values cv
       ON cv.metric_id = m.metric_id AND cv.category_id = 'five_toe_socks'
ORDER BY m.sort_order;
"""

CATEGORY = {
    "category_id": "five_toe_socks",
    "name_cn": "五指袜",
    "name_local": "meias de cinco dedos",
    "site": "Shopee 巴西站",
    "currency": "R$",
    "head_basis": 30,
    "new_window_days": 30,
    "note": "低客单、轻小件、强差异化、弱季节性；预判适合测款而非重仓",
}

# (id, 分组, 指标, 单位, 建议下限, 建议上限, 警戒线, 判定规则, 预判下限, 预判上限)
METRICS = [
    # ---------------- 需求指标 ----------------
    ("monthly_sales", "需求指标", "月销量", "件", 3000, 30000, "<1,000 类目池子太小", None, 2000, 8000),
    ("monthly_sales_growth", "需求指标", "月销量增长率", "%", -5, 80, ">150% 先查是否为促销脉冲", None, -10, 40),
    ("monthly_avg_sales", "需求指标", "月均销量", "件", 2500, 25000, "与月销量比值 0.8-1.3 才算稳", None, 2000, 7000),
    ("monthly_revenue", "需求指标", "月销售额", "R$", 50000, 800000, "<30,000 不做", None, 80000, 250000),
    ("monthly_revenue_growth", "需求指标", "月销售额增长率", "%", -5, 80, "同上, 需与月均比对", None, -10, 40),
    ("monthly_avg_revenue", "需求指标", "月均销售额", "R$", 45000, 700000, "低于月销售额太多=下滑", None, 70000, 220000),
    ("avg_price", "需求指标", "平均价格", "R$", 25, 90, "<25 覆盖不了佣金+跨境运费", None, 30, 45),
    ("avg_rating", "需求指标", "平均星级", "星", 4.3, 4.9, "<4.2 系统性质量/描述问题", None, 4.4, 4.7),
    ("avg_review_count", "需求指标", "平均评分数", "个", 30, 800, "<30 需求未被验证", None, 100, 400),
    ("avg_like_count", "需求指标", "平均点赞数", "个", 50, 3000, "弱指标, 只做交叉验证", None, 200, 1500),
    ("product_growth", "需求指标", "产品增长率", "%", -5, 50, ">80% 供给涌入, 价格战前兆", None, 0, 30),
    # ---------------- 竞争指标 ----------------
    ("seller_count", "竞争指标", "卖家数", "个", 30, 300, "<20 没人验证; >500 红海", None, 60, 200),
    ("seller_concentration", "竞争指标", "卖家集中度", "%", 0, 45, ">60% 头部锁死", None, 25, 45),
    ("seller_source", "竞争指标", "卖家来源", "枚举", None, None, "下拉项: 不限", "不限(本地+跨境混合)", None, None),
    ("brand_count", "竞争指标", "品牌数", "个", 20, 200, "<10 白牌混战, 无品牌壁垒", None, 40, 120),
    ("brand_concentration", "竞争指标", "品牌集中度", "%", 0, 50, ">60% 有强势品牌", None, 15, 35),
    ("cross_border_ratio", "竞争指标", "跨境卖家占比", "%", 30, 70, "<20% 本地供给弱; >85% 纯价格战", None, 50, 75),
    # ---------------- 波动指标 ----------------
    ("head_sales_ratio", "波动指标", "头部销量占比", "%", 20, 50, ">60% 放弃; <15% 无头部", None, 35, 55),
    ("head_avg_sales", "波动指标", "头部月均销量", "件", 100, 1000, ">2,000 单链接动销门槛太高", None, 100, 300),
    ("head_avg_revenue", "波动指标", "头部月均销售额", "R$", 3000, 40000, None, None, 4000, 12000),
    ("head_avg_price", "波动指标", "头部平均价格", "R$", 25, 90, "与类目均价差 >30% 价格带分裂", None, 30, 50),
    ("head_avg_rating", "波动指标", "头部平均星级", "星", 4.4, 4.9, "<4.3 头部也不稳", None, 4.5, 4.8),
    ("head_avg_review_count", "波动指标", "头部平均评分数", "个", 50, 500, ">800 冷启动追不上", None, 100, 350),
    ("new_product_count", "波动指标", "新品数量", "个", 5, 40, "<3 品类没人做(可能没需求)", None, 5, 20),
    ("new_product_ratio", "波动指标", "新品数量占比", "%", 5, 30, ">40% 大量铺货涌入", None, 8, 20),
    ("new_sales_ratio", "波动指标", "新品销量占比", "%", 5, 35, "<3% 新品拿不到量", None, 5, 15),
    ("new_avg_sales", "波动指标", "新品月均销量", "件", 30, 500, None, None, 30, 120),
    ("new_avg_revenue", "波动指标", "新品月均销售额", "R$", 1000, 25000, None, None, 1000, 5000),
    ("new_avg_price", "波动指标", "新品平均价格", "R$", None, None, "相对类目均价 -15% ~ +5%",
     "新品定价在类目均价 -15% ~ +5% 内", 25, 40),
    ("new_avg_review_count", "波动指标", "新品平均评分数", "个", 0, 100, ">150 评论门槛已形成", None, 20, 80),
    ("new_avg_rating", "波动指标", "新品平均星级", "星", 4.5, 5.0, "<4.3 新品品控不稳", None, 4.5, 4.8),
]

# (id, 规则, 表达式, 涉及指标, 原因)
GATES = [
    ("G1", "类目月销售额 < R$100,000", "monthly_revenue < 100000", "monthly_revenue",
     "池子太小, 覆盖不了跨境固定成本"),
    ("G2", "头部销量占比 > 95%", "head_sales_ratio > 95", "head_sales_ratio",
     "头部垄断(站点实测 P50≈81%, P90≈95%), 新链接没有自然流量机会"),
    ("G3", "新品销量占比 < 1%", "new_sales_ratio < 1", "new_sales_ratio",
     "新品拿不到 1% 的销量, 说明算法不给新链接量"),
    ("G4", "头部平均评分数 > 800 且 新品平均评分数 > 150",
     "head_avg_review_count > 800 and new_avg_review_count > 150",
     "head_avg_review_count,new_avg_review_count", "评论门槛已形成, 冷启动成本过高"),
    ("G5", "平均价格 < R$10 或 > R$150", "avg_price < 10 or avg_price > 150", "avg_price",
     "低价覆盖不了成本, 高价撑不起袜子类溢价"),
    ("G6", "平均星级 < 4.2", "avg_rating < 4.2", "avg_rating",
     "品类性质量问题, 改页面救不回来"),
]


def classify(value, rec_min, rec_max):
    """把实际读数映射为 健康/偏低/偏高/待填"""
    if value is None:
        return "待填"
    if rec_min is not None and value < rec_min:
        return "偏低"
    if rec_max is not None and value > rec_max:
        return "偏高"
    return "健康"


def evaluate_gates(values):
    """按 gates 表规则评估一票否决项, 返回 {gate_id: 是否触发}"""
    get = lambda k: values.get(k)  # noqa: E731
    checks = {
        "G1": lambda: get("monthly_revenue") is not None and get("monthly_revenue") < 100000,
        "G2": lambda: get("head_sales_ratio") is not None and get("head_sales_ratio") > 95,
        "G3": lambda: get("new_sales_ratio") is not None and get("new_sales_ratio") < 1,
        "G4": lambda: (get("head_avg_review_count") is not None and get("head_avg_review_count") > 800
                       and get("new_avg_review_count") is not None and get("new_avg_review_count") > 150),
        "G5": lambda: get("avg_price") is not None and (get("avg_price") < 10 or get("avg_price") > 150),
        "G6": lambda: get("avg_rating") is not None and get("avg_rating") < 4.2,
    }
    return {gate_id: bool(fn()) for gate_id, fn in checks.items()}


# 2026-12 实测校准层
# 依据: ShopDora 巴西站 100417「女装-袜子&丝袜-袜子」详情页(最近30天)实测值。
# 早期 METRICS 里的区间是按品类经济经验写的量级, 与站点真实规模差 1-2 个数量级;
# 这里覆盖"建议区间/预判区间", 原值仍保留在 METRICS 中便于追溯。
# 结构: metric_id -> (建议下限, 建议上限, 预判下限, 预判上限)
CALIBRATION = {
    "monthly_sales": (10000, 2000000, 150000, 600000),
    "monthly_sales_growth": (-30, 100, -10, 40),
    "monthly_avg_sales": (30, 2000, 80, 300),
    "monthly_revenue": (100000, 8000000, 300000, 1500000),
    "monthly_revenue_growth": (-30, 100, -10, 40),
    "monthly_avg_revenue": (500, 30000, 150, 800),
    "avg_price": (10, 150, 20, 60),
    "avg_rating": (4.2, 4.9, 4.3, 4.7),
    "avg_review_count": (5, 500, 5, 100),
    "avg_like_count": (100, 10000, 500, 5000),
    "product_growth": (-40, 80, 0, 30),
    "seller_count": (30, 1000, 200, 800),
    "seller_concentration": (0, 90, 20, 60),
    "brand_count": (3, 600, 100, 600),
    "brand_concentration": (0, 40, 0, 20),
    "cross_border_ratio": (1, 60, 2, 30),
    "head_sales_ratio": (40, 95, 30, 60),
    "head_avg_sales": (100, 5000, 1000, 8000),
    "head_avg_revenue": (2000, 50000, 3000, 20000),
    "head_avg_price": (10, 150, 20, 60),
    "head_avg_rating": (4.2, 4.9, 4.4, 4.9),
    "head_avg_review_count": (20, 2000, 100, 1000),
    "new_product_count": (1, 100, 5, 50),
    "new_product_ratio": (0.5, 30, 1, 20),
    "new_sales_ratio": (0.01, 10, 2, 10),
    "new_avg_sales": (0, 2000, 100, 2000),
    "new_avg_revenue": (0, 10000, 500, 5000),
    "new_avg_price": (None, None, 20, 60),
    "new_avg_review_count": (0, 100, 0, 50),
    "new_avg_rating": (3.5, 5.0, 3.5, 4.9),
}


def _apply_calibration(conn):
    for mid, (rmin, rmax, elo, ehi) in CALIBRATION.items():
        conn.execute("UPDATE metrics SET rec_min=?, rec_max=? WHERE metric_id=?",
                     (rmin, rmax, mid))
        conn.execute(
            "UPDATE category_values SET expected_low=?, expected_high=? "
            "WHERE metric_id=? AND category_id=?",
            (elo, ehi, mid, CATEGORY["category_id"]),
        )


def build(db_path=DEFAULT_DB, csv_dir=DEFAULT_CSV_DIR):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    if os.path.exists(db_path):
        os.remove(db_path)

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO categories VALUES (?,?,?,?,?,?,?,?,?)",
            (CATEGORY["category_id"], CATEGORY["name_cn"], CATEGORY["name_local"],
             CATEGORY["site"], CATEGORY["currency"], CATEGORY["head_basis"],
             CATEGORY["new_window_days"], CATEGORY["note"], now),
        )
        for order, row in enumerate(METRICS, start=1):
            (mid, group, name, unit, lo, hi, warn, rule, exp_lo, exp_hi) = row
            conn.execute(
                "INSERT INTO metrics VALUES (?,?,?,?,?,?,?,?,?)",
                (mid, group, name, unit, lo, hi, warn, rule, order),
            )
            conn.execute(
                "INSERT INTO category_values VALUES (?,?,?,?,?,?,?)",
                (CATEGORY["category_id"], mid, exp_lo, exp_hi, None, "待填", None),
            )
        for gate in GATES:
            conn.execute("INSERT INTO gates VALUES (?,?,?,?,?)", gate)
        _apply_calibration(conn)
        conn.commit()
    finally:
        conn.close()

    if csv_dir:
        export_csv(db_path, csv_dir)
    return db_path


def _rows(conn, sql):
    cur = conn.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def export_csv(db_path=DEFAULT_DB, csv_dir=DEFAULT_CSV_DIR):
    os.makedirs(csv_dir, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        report = _rows(conn, "SELECT * FROM v_category_report ORDER BY 序号")
        gates = _rows(conn, "SELECT gate_id, rule_cn, expression, reason FROM gates ORDER BY gate_id")
    finally:
        conn.close()

    metrics_path = os.path.join(csv_dir, "metrics.csv")
    with open(metrics_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["分组", "序号", "指标ID", "指标", "单位", "建议下限", "建议上限", "警戒线", "判定规则"])
        for r in report:
            w.writerow([r["分组"], r["序号"], r["指标ID"], r["指标"], r["单位"],
                        r["建议下限"], r["建议上限"], r["警戒线"], r["判定规则"]])

    values_path = os.path.join(csv_dir, "category_values.csv")
    with open(values_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["指标", "单位", "建议下限", "建议上限", "预判下限", "预判上限", "实际值", "状态"])
        for r in report:
            w.writerow([r["指标"], r["单位"], r["建议下限"], r["建议上限"],
                        r["预判下限"], r["预判上限"], r["实际值"], r["状态"]])

    gates_path = os.path.join(csv_dir, "gates.csv")
    with open(gates_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["编号", "规则", "表达式", "原因"])
        for g in gates:
            w.writerow([g["gate_id"], g["rule_cn"], g["expression"], g["reason"]])

    return metrics_path, values_path, gates_path


def load_report(db_path=DEFAULT_DB):
    conn = sqlite3.connect(db_path)
    try:
        return _rows(conn, "SELECT * FROM v_category_report ORDER BY 序号")
    finally:
        conn.close()


def set_actual(db_path, metric_id, value, category_id="five_toe_socks"):
    """填入工具实测值, 并自动更新 健康/偏低/偏高"""
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT rec_min, rec_max FROM metrics WHERE metric_id=?", (metric_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"未知指标: {metric_id}")
        status = classify(value, row[0], row[1])
        conn.execute(
            "UPDATE category_values SET actual_value=?, status=? WHERE category_id=? AND metric_id=?",
            (value, status, category_id, metric_id),
        )
        conn.commit()
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser(description="构建 Shopee 类目基准数据库并导出 CSV")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--csv-dir", default=DEFAULT_CSV_DIR)
    args = ap.parse_args()
    db_path = build(args.db, args.csv_dir)
    groups = {}
    for m in METRICS:
        groups[m[1]] = groups.get(m[1], 0) + 1
    print(f"[OK] 数据库: {db_path}")
    print(f"     指标 {len(METRICS)} 个 | " + " | ".join(f"{k} {v}" for k, v in groups.items()))
    print(f"     否决规则 {len(GATES)} 条 | 类目 {CATEGORY['name_cn']}({CATEGORY['site']})")
    if args.csv_dir:
        print(f"[OK] CSV: {os.path.join(args.csv_dir, 'metrics.csv')}")
        print(f"          {os.path.join(args.csv_dir, 'category_values.csv')}")
        print(f"          {os.path.join(args.csv_dir, 'gates.csv')}")


if __name__ == "__main__":
    main()
