# -*- coding: utf-8 -*-
"""
generate_dirty_data.py
生成电商 8 张核心业务表的"脏"样本数据，用于演示与测试 clean_ecommerce.py。

运行:
    python generate_dirty_data.py
输出:
    data/raw/users.csv       用户表
    data/raw/products.csv    商品表
    data/raw/orders.csv      订单表
    data/raw/behaviors.csv   用户行为表
    data/raw/reviews.csv     评价表
    data/raw/payments.csv    支付表
    data/raw/logistics.csv   物流表
    data/raw/merchants.csv   商家表

每张表都注入了电商常见的脏数据:
    缺失值 / 重复行 / 格式不统一(时间、金额、手机号) / 异常值 / 逻辑冲突 /
    乱码 / HTML标签 / 表情符号

表间关系(与旧版的关键差异):
    旧版评价/支付/物流的 order_id 是随机生成的, 与订单表 0% 匹配, 任何 join 都会得到空表。
    本版先造用户、商品、订单, 再让子表从订单表取样:
        - reviews/payments/logistics.order_id 一定能在 orders 中找到
        - reviews/payments/logistics.user_id/product_id 继承自所关联的订单
        - payments.pay_amount 与订单 pay_price 同源, 便于做跨表金额校验
    同时保留脏数据注入(未来时间、时间倒挂、非法状态、退款超支付等), 用来驱动清洗与校验。
"""
import os
import random
import sys

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

random.seed(2024)
np.random.seed(2024)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE_DIR, "data", "raw")

START = pd.Timestamp("2022-06-01")
SPAN_DAYS = 1300

BAD_TIME = ["", None, "未知", "2023-13-45", "not-a-date"]
BAD_TIME_SET = {"", "未知", "2023-13-45", "not-a-date", "None", "nan"}
TIME_FORMATS = ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d",
                "%Y/%m/%d %H:%M", "%Y%m%d", "%Y年%m月%d日"]

ORDER_STAGES = ["待付款", "已支付", "已发货", "已完成", "已取消"]
ORDER_STAGE_WEIGHTS = [8, 12, 30, 42, 8]
STATUS_SYNONYMS = {
    "待付款": ["待支付", "未支付"],
    "已支付": ["已付款", "paid", "PAID"],
    "已发货": ["已发货"],
    "已完成": ["已签收", "完成"],
    "已取消": ["取消"],
}


def save(df, name):
    public = df[[c for c in df.columns if not str(c).startswith("_")]]
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"{name}.csv")
    public.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"  [OK] {name}.csv  {len(public)} 行 -> {path}")


def strip_internal(df):
    """去掉生成器内部使用的辅助列(_stage/_pay 等), 供测试复用"""
    return df[[c for c in df.columns if not str(c).startswith("_")]]


def rand_ts(future_p=0.0):
    """一个可能被推到未来的时间点"""
    t = START + pd.Timedelta(days=random.randint(0, SPAN_DAYS),
                             hours=random.randint(0, 23),
                             minutes=random.randint(0, 59))
    if future_p and random.random() < future_p:
        t += pd.Timedelta(days=3000)
    return t


def fmt_time(ts, bad_p=0.03):
    """格式化为多种"脏"时间字符串; bad_p 概率返回非法值"""
    if ts is None:
        return None
    if random.random() < bad_p:
        return random.choice(BAD_TIME)
    return ts.strftime(random.choice(TIME_FORMATS))


def dirty_time(future_p=0.05, bad_p=0.05):
    """一个完整"脏"时间: 多种格式混合 / 非法值 / 未来日期"""
    if random.random() < bad_p:
        return random.choice(BAD_TIME)
    return rand_ts(future_p).strftime(random.choice(TIME_FORMATS))


def money_exact(value):
    """金额字符串: 仅使用可精确解析回原值的两种写法(供跨表金额校验)"""
    return f"￥{value:,.2f}" if random.random() < 0.6 else f"{value:.2f}"


def dirty_money(value, bad_p=0.10):
    """一个"脏"金额: 前缀/单位/四舍五入/非法值混用"""
    r = random.random()
    if r < bad_p:
        return random.choice([None, -10, "￥0", "未知"])
    if r < 0.55:
        return f"￥{value:,.2f}"
    if r < 0.85:
        return f"{value:.0f}元"
    return f"{value:.2f}"


def dirty_status(stage):
    """订单状态: 以业务阶段为准, 再注入同义词/非法值"""
    if stage == "已取消":
        return random.choice(["已取消", "取消"])
    r = random.random()
    if r < 0.06:
        return random.choice([None, "已付款了", "处理中"])
    if r < 0.40:
        return random.choice(STATUS_SYNONYMS[stage])
    return stage


def _invert(ts, p=0.06, hours=(6, 30), days=(0, 0)):
    """按概率把时间往前挪, 制造"时间倒挂"的脏数据"""
    if ts is None or random.random() >= p:
        return ts
    delta = pd.Timedelta(days=random.randint(*days), hours=random.randint(*hours))
    return ts - delta


def gen_users(n=220):
    uids = [f"U{i:04d}" for i in range(1, n + 1)]
    gender = [random.choice(["男", "女", "M", "F", "male", "female", "未知", "1", "0", None, ""])
              for _ in range(n)]
    ages = np.random.randint(1, 80, n).astype(object)
    for i in random.sample(range(n), 10):
        ages[i] = None
    ages[10], ages[11], ages[12] = -3, 150, "35岁"
    phones = []
    for _ in range(n):
        r = random.random()
        if r < 0.60:
            phones.append(f"1{random.choice('3456789')}{random.randint(100000000, 999999999)}")
        elif r < 0.70:
            p = f"138{random.randint(10000000, 99999999)}"
            phones.append(f"{p[:3]} {p[3:7]} {p[7:]}")
        elif r < 0.78:
            p = f"139{random.randint(10000000, 99999999)}"
            phones.append(f"{p[:3]}-{p[3:7]}-{p[7:]}")
        elif r < 0.85:
            phones.append("1234567")
        elif r < 0.92:
            phones.append(None)
        else:
            phones.append("")
    city = random.choices(["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", None],
                          weights=[2, 2, 1, 1, 1, 1, 1, 1], k=n)
    level = [random.choice([1, 2, 3, 4, 5, None, 9, "银卡", "金卡"]) for _ in range(n)]
    df = pd.DataFrame({
        "user_id": uids, "gender": gender, "age": ages, "city": city,
        "phone": phones, "register_time": [dirty_time() for _ in range(n)],
        "member_level": level,
    })
    return pd.concat([df, df.iloc[:8]], ignore_index=True)  # 注入 8 行重复


def gen_products(n=180):
    pids = [f"P{i:04d}" for i in range(1, n + 1)]
    base = ["手机", "连衣裙", "运动鞋", "蓝牙耳机", "扫地机器人", "美妆套装", "笔记本电脑", "牛奶", "口红", "牛仔裤"]
    cats = ["手机", "女装", "鞋靴", "数码配件", "家用电器", "美妆", "电脑办公", "食品生鲜", "美妆", "女装"]
    names, dirty_cats, brands, prices, stocks, statuses = [], [], [], [], [], []
    for i in range(n):
        k = i % len(base)
        names.append(random.choice([base[k], base[k] + " ", "  " + base[k]]))
        dirty_cats.append(random.choice([cats[k], cats[k] + " ", " " + cats[k], None, cats[k] + "类", "unknown"]))
        brands.append(random.choice(["华为", "Apple", "苹果", "小米", None, " 小米 ", "Nike"]))
        price = random.uniform(20, 8000)
        r = random.random()
        if r < 0.75:
            prices.append(f"￥{price:,.2f}")
        elif r < 0.85:
            prices.append(f"{price:.0f}元")
        elif r < 0.90:
            prices.append(-50)
        elif r < 0.95:
            prices.append(None)
        else:
            prices.append(99999999)
        stocks.append(random.choice([random.randint(0, 500), -5, None, 0]))
        statuses.append(random.choice(["上架", "下架", "ON", "off", "在售", 1, 0, None]))
    df = pd.DataFrame({
        "product_id": pids, "product_name": names, "category": dirty_cats,
        "brand": brands, "price": prices, "stock": stocks, "status": statuses,
    })
    return pd.concat([df, df.iloc[:6]], ignore_index=True)  # 注入 6 行重复


def _new_order_id(used):
    while True:
        oid = f"O{random.randint(10_000_000, 99_999_999)}"
        if oid not in used:
            used.add(oid)
            return oid


def gen_orders(n=300, users=None, products=None):
    """订单表: 生成业务阶段 -> 派生时间链 -> 注入格式/倒挂脏数据。

    内部列(_stage/_pay/_pay_ts/_ship_ts/_recv_ts/_ot_ok)供子表关联使用, 保存时剔除。
    """
    if users is None or products is None:
        raise ValueError("gen_orders 需要 users / products 作为主数据池")
    uids = users["user_id"].tolist()
    pids = products["product_id"].tolist()
    used = set()
    rows = []
    for _ in range(n):
        stage = random.choices(ORDER_STAGES, weights=ORDER_STAGE_WEIGHTS, k=1)[0]
        oid = _new_order_id(used)
        ot = rand_ts(future_p=0.05)

        pay = ship = recv = None
        if stage in ("已支付", "已发货", "已完成"):
            pay = ot + pd.Timedelta(hours=random.randint(1, 48))
        if stage in ("已发货", "已完成"):
            ship = pay + pd.Timedelta(hours=random.randint(2, 72))
        if stage == "已完成":
            recv = ship + pd.Timedelta(hours=random.randint(6, 144))

        pay_d = _invert(pay, hours=(6, 30))
        ship_d = _invert(ship, days=(1, 3))
        recv_d = _invert(recv, days=(1, 4))

        order_time = fmt_time(ot, bad_p=0.02)
        origin = round(random.uniform(20, 8000), 2)
        paid_num = round(origin * random.uniform(0.7, 1.2), 2)  # 可能高于原价(逻辑冲突)
        qty = random.randint(1, 5) if random.random() < 0.85 else random.choice([0, -2, 300, None])

        rows.append({
            "order_id": oid,
            "user_id": random.choice(uids),
            "product_id": random.choice(pids),
            "order_time": order_time,
            "pay_time": fmt_time(pay_d),
            "ship_time": fmt_time(ship_d),
            "receive_time": fmt_time(recv_d),
            "origin_price": dirty_money(origin),
            "pay_price": money_exact(paid_num),
            "quantity": qty,
            "status": dirty_status(stage),
            "_stage": stage,
            "_ot_ok": order_time is not None and order_time not in BAD_TIME_SET,
            "_pay": paid_num,
            "_pay_ts": pay,
            "_ship_ts": ship,
            "_recv_ts": recv,
        })
    df = pd.DataFrame(rows)
    # 完全重复行(主键重复)是电商导出常见问题; 子表只关联保留的第一条
    return pd.concat([df, df.sample(frac=0.10, random_state=11)], ignore_index=True)


def _order_truth(orders):
    """子表关联用的"干净订单真身": 去掉重复行, 只保留 order_time 可解析的订单"""
    truth = orders.drop_duplicates(subset=["order_id"], keep="first")
    return truth[truth["_ot_ok"]].copy()


def gen_behaviors(n=400, users=None, products=None):
    if users is None or products is None:
        raise ValueError("gen_behaviors 需要 users / products 作为主数据池")
    uid_pool = users["user_id"].tolist()
    pid_pool = products["product_id"].tolist()
    df = pd.DataFrame({
        "user_id": [random.choice(uid_pool) for _ in range(n)],
        "product_id": [random.choice(pid_pool) for _ in range(n)],
        "action": [random.choice(["pv", "buy", "cart", "fav", "浏览", "购买", "收藏", "加购", None, "下单"])
                   for _ in range(n)],
        "behavior_time": [dirty_time() for _ in range(n)],
    })
    return pd.concat([df, df.sample(30, random_state=7)], ignore_index=True)  # 30 行完全重复


def _mojibake(s):
    """utf-8 字节被当作 gbk 解码产生的乱码"""
    try:
        return s.encode("utf-8").decode("gbk")
    except Exception:
        return "锟斤拷" + s


def gen_reviews(n=180, orders=None):
    if orders is None:
        raise ValueError("gen_reviews 需要 orders 作为关联表")
    truth = _order_truth(orders)
    pool = truth[truth["_stage"] == "已完成"]
    if pool.empty:
        pool = truth
    picked = pool.sample(n=n, replace=True, random_state=9)

    good = ["很好", "物流很快", "质量不错", "性价比高", "值得购买"]
    bad = ["一般", "不太满意", "有点失望", "质量差"]
    rows = []
    for i, o in enumerate(picked.to_dict("records"), start=1):
        base = random.choice(good + bad)
        r = random.random()
        if r < 0.55:
            text = base
        elif r < 0.65:
            text = f"<p>{base}</p>"
        elif r < 0.72:
            text = base + "\n\n\n"
        elif r < 0.78:
            text = base + "👍😀"
        elif r < 0.84:
            text = "  " + base + "  "
        elif r < 0.90:
            text = _mojibake(base + "，很快！")
        elif r < 0.95:
            text = None
        else:
            text = ""
        rating = random.randint(1, 5)
        if random.random() < 0.10:
            rating = random.choice([0, 6, 9, None, "五星", 4.5])
        base_ts = o["_recv_ts"] if o["_recv_ts"] is not None else o["_pay_ts"]
        review_ts = (base_ts or rand_ts()) + pd.Timedelta(hours=random.randint(1, 240))
        rows.append({
            "review_id": f"R{i:05d}",
            "order_id": o["order_id"],
            "user_id": o["user_id"],
            "product_id": o["product_id"],
            "rating": rating,
            "review_text": text,
            "review_time": fmt_time(review_ts),
        })
    return pd.DataFrame(rows)


def gen_payments(n=240, orders=None):
    """支付表: 一单至多一条(不放回抽样), 金额与订单实付同源"""
    if orders is None:
        raise ValueError("gen_payments 需要 orders 作为关联表")
    truth = _order_truth(orders)
    pool = truth[truth["_stage"].isin(["已支付", "已发货", "已完成"])]
    take = min(n, len(pool))
    picked = pool.sample(n=take, random_state=5)

    rows = []
    for i, o in enumerate(picked.to_dict("records"), start=1):
        pay_amt = o["_pay"]
        r = random.random()
        if r < 0.55:
            refund = 0
        elif r < 0.80:
            refund = round(random.uniform(1, max(2.0, min(300.0, pay_amt))), 2)
        elif r < 0.90:
            refund = round(pay_amt * random.uniform(1.1, 2.0), 2)  # 超过支付额
        elif r < 0.95:
            refund = None
        else:
            refund = -5
        pay_ts = (o["_pay_ts"] or rand_ts()) + pd.Timedelta(hours=random.randint(-2, 5))
        rows.append({
            "payment_id": f"PAY{i:06d}",
            "order_id": o["order_id"],
            "pay_method": random.choice(["支付宝", "微信支付", "银行卡", "ALIPAY", "WECHAT", "银联", None, "其他"]),
            "pay_amount": money_exact(pay_amt),
            "refund_amount": refund,
            "pay_time": fmt_time(pay_ts),
        })
    return pd.DataFrame(rows)


def gen_logistics(n=200, orders=None):
    if orders is None:
        raise ValueError("gen_logistics 需要 orders 作为关联表")
    truth = _order_truth(orders)
    pool = truth[truth["_stage"].isin(["已发货", "已完成"])]
    take = min(n, len(pool))
    picked = pool.sample(n=take, random_state=7)

    rows = []
    for i, o in enumerate(picked.to_dict("records"), start=1):
        ship_ts = o["_ship_ts"] or o["_pay_ts"] or rand_ts()
        sign_ts = ship_ts + pd.Timedelta(days=random.randint(-2, 5))  # 可能早于发货
        rows.append({
            "logistics_id": f"L{i:06d}",
            "order_id": o["order_id"],
            "express_company": random.choice(["顺丰速运", "顺丰", "圆通", "中通", "韵达", "EMS", "邮政", None, "SF"]),
            "tracking_no": random.choice([f"SF{random.randint(10 ** 11, 10 ** 12 - 1)}",
                                          f"YT{random.randint(10 ** 11, 10 ** 12 - 1)}", None, " 123456 "]),
            "ship_time": fmt_time(ship_ts),
            "sign_time": fmt_time(sign_ts),
            "address": random.choice(["浙江省杭州市西湖区文一西路 100 号", "北京市朝阳区建国路 88 号", None,
                                      " 广东省深圳市南山区 ", "", "上海市浦东新区 世纪大道 1 号"]),
        })
    return pd.DataFrame(rows)


def gen_merchants(n=100):
    cats = ["手机", "女装", "鞋靴", "数码配件", "家用电器", "美妆"]
    ratings = []
    for _ in range(n):
        r = random.random()
        if r < 0.6:
            ratings.append(round(random.uniform(3.5, 5), 1))
        elif r < 0.8:
            ratings.append(round(random.uniform(7, 10), 1))  # 10 分制混入
        elif r < 0.9:
            ratings.append(None)
        else:
            ratings.append(-1)
    fans = []
    for _ in range(n):
        r = random.random()
        if r < 0.6:
            fans.append(random.randint(0, 200000))
        elif r < 0.75:
            fans.append(f"{random.uniform(0.1, 20):.1f}万")
        elif r < 0.85:
            fans.append(None)
        else:
            fans.append(-100)
    rr = []
    for _ in range(n):
        r = random.random()
        if r < 0.6:
            rr.append(round(random.uniform(0, 0.3), 3))
        elif r < 0.8:
            rr.append(round(random.uniform(1, 30), 1))  # 百分数混入
        elif r < 0.9:
            rr.append(None)
        else:
            rr.append(-0.1)
    df = pd.DataFrame({
        "merchant_id": [f"M{i:04d}" for i in range(1, n + 1)],
        "merchant_name": [random.choice(["华鑫旗舰店", "优选专营店", None, " 星辰专卖店 ", "百川数码"])
                          for _ in range(n)],
        "main_category": [random.choice([c, c + " ", None, c + "类", "unknown"])
                          for c in [random.choice(cats) for _ in range(n)]],
        "store_rating": ratings,
        "open_time": [dirty_time(future_p=0.15) for _ in range(n)],
        "fans_count": fans, "return_rate": rr,
    })
    return df


def main():
    print("开始生成电商脏样本数据 ...")
    users = gen_users()
    products = gen_products()
    orders = gen_orders(users=users, products=products)
    save(users, "users")
    save(products, "products")
    save(orders, "orders")
    save(gen_behaviors(users=users, products=products), "behaviors")
    save(gen_reviews(orders=orders), "reviews")
    save(gen_payments(orders=orders), "payments")
    save(gen_logistics(orders=orders), "logistics")
    save(gen_merchants(), "merchants")
    print(f"\n全部生成完毕 -> {OUT_DIR}")


if __name__ == "__main__":
    main()
