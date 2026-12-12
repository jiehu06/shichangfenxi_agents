# -*- coding: utf-8 -*-
"""
clean_ecommerce.py
电商样本数据一键清洗脚本 —— 覆盖 8 张核心业务表，输出统一格式。

用法:
    python clean_ecommerce.py
    python clean_ecommerce.py --input-dir <原始数据目录> --output-dir <输出目录>

输出:
    <输出目录>/<表名>.csv              清洗后的数据
    <输出目录>/cleaning_report.txt     文本版清洗报告
    <输出目录>/cleaning_report.csv     机器可读清洗报告
    <输出目录>/validation_report.txt   跨表一致性校验报告(由 validate_ecommerce 生成)

统一输出格式约定:
    1. 编码       : 全部 utf-8-sig (Excel 可直接打开)
    2. 时间       : 全部 "YYYY-MM-DD HH:MM:SS" 字符串
    3. 金额       : 保留 2 位小数
    4. 比率       : 统一 0~1 小数 (保留 4 位)
    5. 缺失值     : 统一为空字符串
    6. 枚举值     : 统一为中文标准值 (见各表映射, 如 性别=男/女/未知)
    7. 列顺序     : 统一为约定列 + 附加列
    8. 未来时间   : 晚于今天的值截断到今天并计数, 不再留给下游
    9. 冲突保留   : 被规则修正过的值以布尔标记列留痕, 不静默覆盖
                   (orders.price_conflict / payments.refund_anomaly /
                    reviews.rating_text_conflict)

说明:
    - 列名与 EXPECTED_COLUMNS 一致即可; 缺失的列自动补空并跳过处理。
    - 主键缺失的行剔除; 主键重复只保留第一条。
    - 所有清洗动作(填充/置空/换算/截断/修正)均记录在清洗报告中, 便于回溯。
    - 清洗只做"可判定的规则修正", 不做业务推断; 推断类字段(类目)优先用
      原始类目, 其次用名称关键词还原, 都无法判定才标"未知", 不伪造"其他"。
"""
import argparse
import os
import re
import sys
from datetime import datetime

import numpy as np
import pandas as pd

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TODAY = pd.Timestamp.now().normalize()

# ---------------- 表结构定义 ----------------
EXPECTED_COLUMNS = {
    "users":     ["user_id", "gender", "age", "city", "phone", "register_time", "member_level"],
    "products":  ["product_id", "product_name", "category", "brand", "price", "stock", "status"],
    "orders":    ["order_id", "user_id", "product_id", "order_time", "pay_time", "ship_time",
                  "receive_time", "origin_price", "pay_price", "quantity", "status"],
    "behaviors": ["user_id", "product_id", "action", "behavior_time"],
    "reviews":   ["review_id", "order_id", "user_id", "product_id", "rating", "review_text", "review_time"],
    "payments":  ["payment_id", "order_id", "pay_method", "pay_amount", "refund_amount", "pay_time"],
    "logistics": ["logistics_id", "order_id", "express_company", "tracking_no", "ship_time", "sign_time", "address"],
    "merchants": ["merchant_id", "merchant_name", "main_category", "store_rating", "open_time",
                  "fans_count", "return_rate"],
}
KEY_COLUMNS = {
    "users": ["user_id"], "products": ["product_id"], "orders": ["order_id"],
    "behaviors": ["user_id", "product_id"], "reviews": ["review_id"],
    "payments": ["payment_id"], "logistics": ["logistics_id"], "merchants": ["merchant_id"],
}
TABLES = list(EXPECTED_COLUMNS.keys())

# ---------------- 枚举值标准化映射 ----------------
GENDER_MAP = {"男": "男", "m": "男", "male": "男", "1": "男", "男性": "男",
              "女": "女", "f": "女", "female": "女", "0": "女", "女性": "女"}
MEMBER_LEVEL_MAP = {"银卡": 2, "金卡": 4, "普通": 1, "钻石": 5}
RATING_TEXT_MAP = {"五星": 5, "四星": 4, "三星": 3, "二星": 2, "一星": 1}
PRODUCT_STATUS_MAP = {"上架": "在售", "在售": "在售", "on": "在售", "1": "在售",
                      "下架": "下架", "off": "下架", "0": "下架"}
ORDER_STATUS_MAP = {"待付款": "待付款", "待支付": "待付款", "未支付": "待付款",
                    "已支付": "已支付", "已付款": "已支付", "paid": "已支付",
                    "已发货": "已发货", "已完成": "已完成", "已签收": "已完成",
                    "已取消": "已取消", "取消": "已取消"}
ACTION_MAP = {"pv": "浏览", "浏览": "浏览", "查看": "浏览", "view": "浏览",
              "buy": "购买", "购买": "购买", "下单": "购买", "purchase": "购买",
              "cart": "加购", "加购": "加购", "加入购物车": "加购",
              "fav": "收藏", "收藏": "收藏", "关注": "收藏", "favorite": "收藏"}
PAY_METHOD_MAP = {"支付宝": "支付宝", "alipay": "支付宝", "zhifubao": "支付宝",
                  "微信": "微信支付", "微信支付": "微信支付", "wechat": "微信支付", "wx": "微信支付",
                  "银行卡": "银行卡", "银联": "银行卡", "unionpay": "银行卡",
                  "其他": "其他"}
EXPRESS_MAP = {"顺丰": "顺丰速运", "顺丰速运": "顺丰速运", "sf": "顺丰速运",
               "圆通": "圆通", "圆通速递": "圆通",
               "中通": "中通", "中通快递": "中通",
               "韵达": "韵达", "韵达快递": "韵达",
               "ems": "邮政EMS", "邮政": "邮政EMS", "邮政ems": "邮政EMS", "中国邮政": "邮政EMS"}
CATEGORY_MAP = {
    "手机": "手机", "手机通讯": "手机", "手机类": "手机", "iphone": "手机",
    "女装": "女装", "连衣裙": "女装", "服装": "女装",
    "鞋靴": "鞋靴", "运动鞋": "鞋靴", "鞋子": "鞋靴",
    "数码配件": "数码配件", "蓝牙耳机": "数码配件", "耳机": "数码配件",
    "家用电器": "家用电器", "扫地机器人": "家用电器", "家电": "家用电器",
    "美妆": "美妆", "美妆套装": "美妆", "护肤品": "美妆", "口红": "美妆", "化妆品": "美妆",
    "电脑办公": "电脑办公", "笔记本电脑": "电脑办公",
    "食品生鲜": "食品生鲜", "牛奶": "食品生鲜",
}
# 类目缺失时, 用名称关键词兜底还原(按顺序匹配, 先命中先得)
CATEGORY_KEYWORDS = {
    "手机": ["手机", "iphone", "galaxy", "mate"],
    "女装": ["连衣裙", "牛仔", "裙", "t恤", "女装", "外套"],
    "鞋靴": ["鞋", "靴"],
    "数码配件": ["耳机", "数码", "充电", "数据线", "音箱"],
    "家用电器": ["扫地", "家电", "冰箱", "洗衣机", "空调"],
    "美妆": ["口红", "美妆", "护肤", "面膜", "化妆", "香水"],
    "电脑办公": ["笔记本", "电脑", "键盘", "显示器"],
    "食品生鲜": ["牛奶", "生鲜", "零食", "食品", "水果"],
}
# 统一输出的小数位数
DECIMALS = {"price": 2, "origin_price": 2, "pay_price": 2, "pay_amount": 2,
            "refund_amount": 2, "store_rating": 2, "return_rate": 4}

# ---------------- 通用清洗工具 ----------------
_HTML_TAG = re.compile(r"<[^>]+>")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS = re.compile(r"\s+")
_EMOJI = re.compile(r"[\U0001F000-\U0001F9FF\U00002600-\U000027BF\U0001FA00-\U0001FAFF︀-️]")
_MOJIBAKE_HINT = "锟斤拷銆鍟鎶鐨鐢娿戦"

# 好评词: 覆盖电商评价里的常见正向表达(原词表只有 好/满意/推荐/喜欢/棒/赞, 漏抓严重)
_POS_TEXT = re.compile(
    r"好|满意|推荐|喜欢|棒|赞|不错|值得|性价比|超值|回购|给力|完美|优秀|实惠|好用|舒服|很快|迅速|正品"
)
# 否定语境: "不太满意" "不推荐" "不好" 这类先剔除, 避免把差评当好评
# 注意不要把"不错"当成"不+错"否掉, 它是好评词
_NEG_POS = re.compile(
    r"(?:不|没|无|未|别)(?:太|够|怎么|很|是|算)?(?:好|满意|推荐|喜欢|快|值得|给力|实惠|好用)"
)


def read_csv_smart(path):
    """自动检测编码读取 CSV"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            df = pd.read_csv(path, encoding=enc)
            df.columns = [str(c).strip() for c in df.columns]
            return df
        except UnicodeDecodeError:
            continue
    raise ValueError(f"无法识别文件编码: {path}")


def repair_mojibake(s):
    """修复 utf-8 被当作 gbk 解码产生的乱码 (如 鍟嗗搧 -> 商品)"""
    if not any(c in s for c in _MOJIBAKE_HINT):
        return s
    try:
        fixed = s.encode("gbk").decode("utf-8")
        if fixed != s and fixed.isprintable():
            return fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return s


def clean_text(s):
    """文本清洗: 去 HTML 标签 / 表情符号 / 控制字符 / 多余空白 / 修复乱码"""
    if s is None or (isinstance(s, float) and pd.isna(s)):
        return None
    if not isinstance(s, str):
        s = str(s)
    s = _HTML_TAG.sub("", s)
    s = _EMOJI.sub("", s)
    s = repair_mojibake(s)
    s = _CONTROL.sub("", s)
    s = _WS.sub(" ", s)
    s = s.strip()
    return s if s else ""


def normalize_datetime_series(series, max_date=None, stats=None):
    """统一时间解析: 支持 - / 年月日 YYYYMMDD 10位时间戳; 返回 datetime64。

    max_date 给定时, 晚于该日期的"未来时间"会被截断到 max_date(而不是置空),
    避免整行因未来时间被丢、进而造成下游子表外键悬空; 截断条数写入 stats["future"]。
    """
    s = series.astype(str).str.strip()
    s = s.replace({"": None, "nan": None, "None": None, "未知": None,
                   "not-a-date": None, "invalid": None})
    out = pd.to_datetime(s, errors="coerce", format="mixed")
    cn = s.str.match(r"^\d{4}年\d{1,2}月\d{1,2}日", na=False) & out.isna()
    if cn.any():
        fixed = s[cn].str.replace("年", "-").str.replace("月", "-").str.replace("日", "")
        out[cn] = pd.to_datetime(fixed, errors="coerce")
    ts = s.str.match(r"^\d{10}$", na=False) & out.isna()
    if ts.any():
        out[ts] = pd.to_datetime(pd.to_numeric(s[ts], errors="coerce"), unit="s", errors="coerce")
    if max_date is not None:
        future = out.notna() & (out > max_date)
        if stats is not None:
            stats["future"] = int(future.sum())
        out = out.where(~future, max_date)
    return out


def to_clean_number(series, min_val=None, max_val=None):
    """数值清洗: 去 ￥/元/逗号/空格, 非法与越界值置空"""
    s = series.astype(str).str.strip()
    for ch in ("￥", "¥", "元", ",", "，", " ", "CNY"):
        s = s.str.replace(ch, "", regex=False)
    num = pd.to_numeric(s, errors="coerce")
    if min_val is not None:
        num = num.where(num >= min_val, np.nan)
    if max_val is not None:
        num = num.where(num <= max_val, np.nan)
    return num


def parse_fans(series):
    """粉丝数解析: "1.2万" -> 12000"""
    s = series.astype(str).str.strip()
    out = pd.Series(np.nan, index=series.index, dtype=float)
    wan = s.str.match(r"^[\d.]+万$", na=False)
    if wan.any():
        digits = s[wan].str.replace("万", "", regex=False)
        out[wan] = pd.to_numeric(digits, errors="coerce") * 10000
    plain = (~wan) & s.str.match(r"^-?\d+(\.\d+)?$", na=False)
    if plain.any():
        out[plain] = pd.to_numeric(s[plain], errors="coerce")
    return out


def _map_category(v):
    """枚举映射; 无法判定返回 None(交给名称关键词兜底), 不直接伪造"其他"。"""
    if v in CATEGORY_MAP:
        return CATEGORY_MAP[v]
    if v.endswith("类") and v[:-1] in CATEGORY_MAP:
        return CATEGORY_MAP[v[:-1]]
    if v in ("", "nan", "none", "unknown", "null", "未知"):
        return None
    if v == "其他":
        return "其他"
    return v


def _infer_category(name):
    """用商品名/店铺名关键词推断类目; 推断不出返回 None"""
    for cat, keywords in CATEGORY_KEYWORDS.items():
        for kw in keywords:
            if kw in name:
                return cat
    return None


def standardize_category(series, hint=None):
    """类目标准化: 原始值映射 -> 名称关键词推断 -> 未知。

    返回 (标准化后的列, 统计字典{"mapped", "inferred", "unknown"})。
    hint 传入商品名/店铺名时, 缺失类目可被还原, 避免整列退化成"其他"。
    """
    raw = series.astype(str).str.strip()
    low = raw.str.lower().str.replace(r"\s+", "", regex=True)
    mapped = low.map(_map_category)
    missing = mapped.isna()
    inferred = pd.Series(np.nan, index=series.index, dtype=object)
    if hint is not None and bool(missing.any()):
        hints = hint.astype(str).str.lower().str.replace(r"\s+", "", regex=True)
        inferred = hints.map(_infer_category)
    out = mapped.where(~missing, inferred)
    unknown_mask = out.isna()
    out = out.fillna("未知")
    changed = int((raw != out).sum())
    n_inferred = int((missing & inferred.notna()).sum())
    n_unknown = int(unknown_mask.sum())
    stats = {"mapped": max(0, changed - n_inferred - n_unknown),
             "inferred": n_inferred, "unknown": n_unknown}
    return out, stats


def count_positive_claims(text):
    """统计文本中"未被否定"的好评词个数, 用于低分好评冲突判定"""
    if not isinstance(text, str):
        return 0
    return len(_POS_TEXT.findall(_NEG_POS.sub("", text)))


def _median_fallback(series, fallback):
    med = series.median()
    return fallback if pd.isna(med) else med


class TableReport:
    """收集单表清洗统计"""

    def __init__(self, name):
        self.name = name
        self.rows_in = 0
        self.rows_out = 0
        self.dropped = 0
        self.dups = 0
        self.notes = []

    def log(self, column, action, count):
        if count:
            self.notes.append((column, action, int(count)))


def _dedup_by_keys(df, r, keys, drop_missing=True):
    """主键清洗: 去空、去重, 记录到报告"""
    if drop_missing:
        before = len(df)
        df = df.dropna(subset=keys)
        r.dropped += before - len(df)
    for k in keys:
        if k in df.columns:
            df[k] = df[k].astype(str).str.strip()
    dup_before = len(df)
    df = df.drop_duplicates(subset=keys, keep="first")
    r.dups += dup_before - len(df)
    return df


# ---------------- 各表清洗 ----------------
def clean_users(df):
    r = TableReport("users")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["user_id"])

    before_ok = int(df["gender"].isin(["男", "女"]).sum())
    df["gender"] = df["gender"].astype(str).str.strip().str.lower().map(GENDER_MAP).fillna("未知")
    r.log("gender", "非标准性别规范", len(df) - before_ok)

    age_s = df["age"].astype(str).str.replace(r"[^\d.\-]", "", regex=True)
    age = pd.to_numeric(age_s, errors="coerce")
    age = age.where((age >= 0) & (age <= 120))
    bad = int(age.isna().sum())
    df["age"] = age.fillna(_median_fallback(age, 30)).round().astype(int)
    r.log("age", "异常年龄修正/填充", bad)

    city_raw = df["city"].astype(str).str.strip()
    df["city"] = city_raw.replace({"": "未知", "nan": "未知", "None": "未知"})
    r.log("city", "缺失城市填充", int((city_raw != df["city"]).sum()))

    phone_clean = df["phone"].astype(str).str.strip().str.replace(r"[\s\-]", "", regex=True)
    valid = phone_clean.str.match(r"^1[3-9]\d{9}$")
    invalid = int((~valid).sum())
    df["phone"] = phone_clean.where(valid, "无效号码")
    r.log("phone", "格式清洗/无效标记", invalid)

    st = {}
    t = normalize_datetime_series(df["register_time"], max_date=TODAY, stats=st)
    bad = int(t.isna().sum())
    df["register_time"] = t.fillna(_median_fallback(t, TODAY))
    r.log("register_time", "非法日期按中位数填充", bad)
    r.log("register_time", "未来日期截断到当天", st.get("future", 0))

    s = df["member_level"].apply(lambda v: MEMBER_LEVEL_MAP.get(str(v).strip(), v))
    lvl = pd.to_numeric(s, errors="coerce")
    lvl = lvl.where((lvl >= 1) & (lvl <= 5))
    bad = int(lvl.isna().sum())
    df["member_level"] = lvl.fillna(_median_fallback(lvl, 1)).astype(int)
    r.log("member_level", "非法等级修正/填充", bad)

    r.rows_out = len(df)
    return df, r


def clean_products(df):
    r = TableReport("products")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["product_id"])

    price = to_clean_number(df["price"], min_val=0.01, max_val=100000)
    bad = int(price.isna().sum())
    df["price"] = price.fillna(_median_fallback(price, 100))
    r.log("price", "非法价格修正/填充", bad)

    df["category"], cat_stats = standardize_category(df["category"], df["product_name"])
    r.log("category", "类目标准化", cat_stats["mapped"])
    r.log("category", "类目由商品名称推断", cat_stats["inferred"])
    r.log("category", "类目无法还原标记未知", cat_stats["unknown"])

    brand_raw = df["brand"].astype(str).str.strip()
    df["brand"] = brand_raw.replace({"": "其他", "nan": "其他", "None": "其他"})
    r.log("brand", "品牌清洗", int((brand_raw != df["brand"]).sum()))

    stock = to_clean_number(df["stock"], min_val=0, max_val=10000000)
    bad = int(stock.isna().sum())
    df["stock"] = stock.fillna(0).astype(int)
    r.log("stock", "非法库存修正", bad)

    before_ok = int(df["status"].isin(["上架", "下架"]).sum())
    df["status"] = df["status"].astype(str).str.strip().str.lower().map(PRODUCT_STATUS_MAP).fillna("未知")
    r.log("status", "状态标准化", len(df) - before_ok)

    raw_name = df["product_name"]
    cleaned = df["product_name"].map(clean_text).fillna("未知商品")
    r.log("product_name", "名称清洗", int((raw_name != cleaned).sum()))
    df["product_name"] = cleaned

    r.rows_out = len(df)
    return df, r


def clean_orders(df):
    r = TableReport("orders")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["order_id"])

    stats = {}
    for c in ("order_time", "pay_time", "ship_time", "receive_time"):
        stats.clear()
        raw = df[c]
        norm = normalize_datetime_series(raw, max_date=TODAY, stats=stats)
        r.log(c, "非法时间置空", int((raw.notna() & norm.isna()).sum()))
        r.log(c, "未来时间截断到当天", stats.get("future", 0))
        df[c] = norm
    before = len(df)
    df = df.dropna(subset=["order_time"])
    r.dropped += before - len(df)

    # 时间倒挂: 后段早于前段 -> 置空
    for prev, cur in (("order_time", "pay_time"), ("pay_time", "ship_time"),
                      ("ship_time", "receive_time")):
        mask = df[cur].notna() & df[prev].notna() & (df[cur] < df[prev])
        n = int(mask.sum())
        if n:
            df.loc[mask, cur] = pd.NaT
            r.log(f"{cur} < {prev}", "逻辑冲突置空", n)

    # 阶段级联: 前一段缺失时, 后一段的时间不可信 -> 置空
    cascade = df["pay_time"].isna() & df["ship_time"].notna()
    r.log("ship_time", "缺少支付时间, 发货时间置空", int(cascade.sum()))
    df.loc[cascade, "ship_time"] = pd.NaT
    cascade = df["ship_time"].isna() & df["receive_time"].notna()
    r.log("receive_time", "缺少发货时间, 签收时间置空", int(cascade.sum()))
    df.loc[cascade, "receive_time"] = pd.NaT

    price = to_clean_number(df["origin_price"], min_val=0.01, max_val=100000)
    paid = to_clean_number(df["pay_price"], min_val=0.01, max_val=100000)
    bad = int(price.isna().sum()) + int(paid.isna().sum())
    # 实付高于原价可能来自运费/服务费, 不覆盖原值(否则与支付表金额对不上), 只打标记
    viol = (paid > price) & price.notna() & paid.notna()
    price = price.fillna(paid)
    paid = paid.fillna(price)
    med = _median_fallback(price, 0)
    df["origin_price"] = price.fillna(med)
    df["pay_price"] = paid.fillna(med)
    df["price_conflict"] = viol.astype(int)
    r.log("金额", "非法金额修正", bad)
    r.log("pay_price > origin_price", "实付高于原价(保留原值, price_conflict 标记)", int(viol.sum()))

    qty = to_clean_number(df["quantity"], min_val=1, max_val=200)
    bad = int(qty.isna().sum())
    df["quantity"] = qty.fillna(_median_fallback(qty, 1)).astype(int)
    r.log("quantity", "非法数量修正", bad)

    before_ok = int(df["status"].isin(["待付款", "已支付", "已发货", "已完成", "已取消"]).sum())
    df["status"] = df["status"].astype(str).str.strip().str.lower().map(ORDER_STATUS_MAP).fillna("未知")
    r.log("status", "状态值标准化", len(df) - before_ok)

    # 状态与时间对齐: 时间倒挂被置空后, 原状态可能已不成立 -> 按时间重算
    derived = pd.Series(
        np.select([df["pay_time"].isna(), df["ship_time"].isna(), df["receive_time"].isna()],
                  ["待付款", "已支付", "已发货"], default="已完成"),
        index=df.index,
    )
    live = df["status"] != "已取消"
    unknown = live & (df["status"] == "未知")
    conflict = live & (df["status"] != "未知") & (df["status"] != derived)
    df["status"] = np.where(live, derived, df["status"])
    r.log("status", "未知状态按时间推断", int(unknown.sum()))
    r.log("status", "状态与时间冲突按时间修正", int(conflict.sum()))

    r.rows_out = len(df)
    return df, r


def clean_behaviors(df):
    r = TableReport("behaviors")
    r.rows_in = len(df)
    # 行为表无唯一主键: 只剔除 user_id/product_id 缺失的行
    before = len(df)
    df = df.dropna(subset=["user_id", "product_id"])
    r.dropped += before - len(df)
    df["user_id"] = df["user_id"].astype(str).str.strip()
    df["product_id"] = df["product_id"].astype(str).str.strip()
    # 完全相同的整行记录才视为重复(同一用户多次行为应保留)
    dup_before = len(df)
    df = df.drop_duplicates(keep="first")
    r.dups = dup_before - len(df)

    raw = df["action"].astype(str).str.strip().str.lower()
    before_ok = int(raw.isin(list(ACTION_MAP)).sum())
    df["action"] = raw.map(ACTION_MAP).fillna("未知")
    r.log("action", "行为类型标准化", len(df) - before_ok)

    st = {}
    t = normalize_datetime_series(df["behavior_time"], max_date=TODAY, stats=st)
    df["behavior_time"] = t
    before = len(df)
    df = df.dropna(subset=["behavior_time"])
    r.dropped += before - len(df)
    r.log("behavior_time", "未来时间截断到当天", st.get("future", 0))

    r.rows_out = len(df)
    return df, r


def clean_reviews(df):
    r = TableReport("reviews")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["review_id"])

    rating_raw = df["rating"].astype(str).str.strip()
    mapped = rating_raw.map(RATING_TEXT_MAP)
    num = pd.to_numeric(rating_raw, errors="coerce")
    rating = mapped.where(mapped.notna(), num)
    rating = rating.where((rating >= 1) & (rating <= 5))
    bad = int(rating.isna().sum())
    df["rating"] = rating.fillna(_median_fallback(rating, 4)).round().astype(int)
    r.log("rating", "非法评分修正/填充", bad)

    raw_text = df["review_text"]
    cleaned = df["review_text"].map(clean_text).replace("", "无内容").fillna("无内容")
    df["review_text"] = cleaned
    r.log("review_text", "文本清洗(HTML/表情/乱码/空白)", int((raw_text != cleaned).sum()))

    claims = df["review_text"].map(count_positive_claims)
    conflict = (df["rating"] <= 2) & (claims > 0)
    df["rating_text_conflict"] = conflict.astype(int)
    low_total = int((df["rating"] <= 2).sum())
    r.log("rating vs text", "低分好评冲突标记", int(conflict.sum()))
    r.log("rating<=2", "低分样本数(冲突检出基数)", low_total)

    st = {}
    t = normalize_datetime_series(df["review_time"], max_date=TODAY, stats=st)
    bad = int(t.isna().sum())
    df["review_time"] = t.fillna(_median_fallback(t, TODAY))
    r.log("review_time", "非法时间填充", bad)
    r.log("review_time", "未来时间截断到当天", st.get("future", 0))

    r.rows_out = len(df)
    return df, r


def clean_payments(df):
    r = TableReport("payments")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["payment_id"])

    raw = df["pay_method"].astype(str).str.strip().str.lower()
    before_ok = int(raw.isin(list(PAY_METHOD_MAP)).sum())
    df["pay_method"] = raw.map(PAY_METHOD_MAP).fillna("其他")
    r.log("pay_method", "支付方式标准化", len(df) - before_ok)

    pay = to_clean_number(df["pay_amount"], min_val=0.01, max_val=100000)
    refund = to_clean_number(df["refund_amount"], min_val=0, max_val=100000)
    bad = int(pay.isna().sum()) + int(refund.isna().sum())
    pay = pay.fillna(_median_fallback(pay, 0))
    refund = refund.fillna(0)
    # 退款超过支付额: 钳制为支付额, 但用标记列留痕, 不把异常洗成"全额退款"而无从追溯
    viol = refund > pay
    df["refund_anomaly"] = viol.astype(int)
    df["pay_amount"] = pay
    df["refund_amount"] = refund.where(~viol, pay)
    r.log("金额", "非法金额修正", bad)
    r.log("refund > pay", "退款钳制为支付额(refund_anomaly 标记)", int(viol.sum()))

    st = {}
    t = normalize_datetime_series(df["pay_time"], max_date=TODAY, stats=st)
    bad = int(t.isna().sum())
    df["pay_time"] = t.fillna(_median_fallback(t, TODAY))
    r.log("pay_time", "非法时间填充", bad)
    r.log("pay_time", "未来时间截断到当天", st.get("future", 0))

    r.rows_out = len(df)
    return df, r


def clean_logistics(df):
    r = TableReport("logistics")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["logistics_id"])

    raw = df["express_company"].astype(str).str.strip().str.lower()
    df["express_company"] = raw.map(EXPRESS_MAP).fillna("未知")
    r.log("express_company", "快递公司标准化", int((raw != df["express_company"]).sum()))

    tn_raw = df["tracking_no"].astype(str).str.strip()
    df["tracking_no"] = tn_raw.replace({"": "未知", "nan": "未知", "None": "未知"})
    r.log("tracking_no", "运单号清洗", int((tn_raw != df["tracking_no"]).sum()))

    st = {}
    ship = normalize_datetime_series(df["ship_time"], max_date=TODAY, stats=st)
    bad = int(ship.isna().sum())
    df["ship_time"] = ship.fillna(_median_fallback(ship, TODAY))
    r.log("ship_time", "非法时间填充", bad)
    r.log("ship_time", "未来时间截断到当天", st.get("future", 0))

    st = {}
    sign = normalize_datetime_series(df["sign_time"], max_date=TODAY, stats=st)
    viol = sign.notna() & df["ship_time"].notna() & (sign < df["ship_time"])
    sign = sign.where(~viol)
    n_viol = int(viol.sum())
    missing = int(sign.isna().sum())
    df["sign_time"] = sign.fillna(df["ship_time"])
    r.log("sign < ship", "逻辑冲突置空", n_viol)
    r.log("sign_time", "缺失/冲突用发货时间填充", missing)
    r.log("sign_time", "未来时间截断到当天", st.get("future", 0))

    raw_addr = df["address"]
    df["address"] = df["address"].map(clean_text).replace("", "未知").fillna("未知")
    r.log("address", "地址清洗", int((raw_addr != df["address"]).sum()))

    r.rows_out = len(df)
    return df, r


def clean_merchants(df):
    r = TableReport("merchants")
    r.rows_in = len(df)
    df = _dedup_by_keys(df, r, ["merchant_id"])

    raw_name = df["merchant_name"]
    df["merchant_name"] = df["merchant_name"].map(clean_text).replace("", "未知商家").fillna("未知商家")
    r.log("merchant_name", "名称清洗", int((raw_name != df["merchant_name"]).sum()))

    df["main_category"], cat_stats = standardize_category(df["main_category"], df["merchant_name"])
    r.log("main_category", "类目标准化", cat_stats["mapped"])
    r.log("main_category", "类目由店铺名称推断", cat_stats["inferred"])
    r.log("main_category", "类目无法还原标记未知", cat_stats["unknown"])

    rating = to_clean_number(df["store_rating"], min_val=0, max_val=10)
    ten = (rating > 5) & (rating <= 10)
    n_ten = int(ten.sum())
    rating = rating.where(~ten, rating / 2)
    bad = int(rating.isna().sum())
    df["store_rating"] = rating.fillna(_median_fallback(rating, 4.5))
    r.log("store_rating", "10分制换算为5分制", n_ten)
    r.log("store_rating", "非法评分填充", bad)

    st = {}
    t = normalize_datetime_series(df["open_time"], max_date=TODAY, stats=st)
    bad = int(t.isna().sum())
    df["open_time"] = t.fillna(_median_fallback(t, TODAY))
    r.log("open_time", "非法日期按中位数填充", bad)
    r.log("open_time", "未来日期截断到当天", st.get("future", 0))

    fans = parse_fans(df["fans_count"])
    bad = int(fans.isna().sum())
    fans = fans.where(fans >= 0)
    df["fans_count"] = fans.fillna(_median_fallback(fans, 0)).round().astype("Int64")
    r.log("fans_count", "单位换算(万)/非法修正", bad)

    rr = to_clean_number(df["return_rate"], min_val=0, max_val=100)
    pct = rr > 1
    n_pct = int(pct.sum())
    rr = rr.where(~pct, rr / 100)
    rr = rr.where(rr <= 1)
    bad = int(rr.isna().sum())
    df["return_rate"] = rr.fillna(_median_fallback(rr, 0.05))
    r.log("return_rate", "百分数换算为小数", n_pct)
    r.log("return_rate", "非法值填充", bad)

    r.rows_out = len(df)
    return df, r


CLEANERS = {
    "users": clean_users, "products": clean_products, "orders": clean_orders,
    "behaviors": clean_behaviors, "reviews": clean_reviews, "payments": clean_payments,
    "logistics": clean_logistics, "merchants": clean_merchants,
}


# ---------------- 统一输出格式 ----------------
def standardize_output_format(df):
    """统一输出格式: 时间 -> YYYY-MM-DD HH:MM:SS, 金额/比率 -> 固定小数位"""
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]):
            df[col] = df[col].dt.strftime("%Y-%m-%d %H:%M:%S")
        elif col in DECIMALS and pd.api.types.is_float_dtype(df[col]):
            df[col] = df[col].map(lambda v: f"{v:.{DECIMALS[col]}f}" if pd.notna(v) else "")
        elif pd.api.types.is_float_dtype(df[col]):
            df[col] = df[col].round(2)
    return df


def reorder_columns(df, name):
    """列顺序统一为约定列 + 附加列"""
    expected = [c for c in EXPECTED_COLUMNS[name] if c in df.columns]
    extras = [c for c in df.columns if c not in EXPECTED_COLUMNS[name]]
    return df[expected + extras]


def ensure_columns(df, name):
    """缺失的约定列自动补空"""
    for c in EXPECTED_COLUMNS[name]:
        if c not in df.columns:
            df[c] = np.nan
    return df


# ---------------- 报告输出 ----------------
def write_reports(reports, in_dir, out_dir):
    lines = []
    lines.append("=" * 62)
    lines.append("                电商样本数据清洗报告")
    lines.append("=" * 62)
    lines.append(f"生成时间 : {datetime.now():%Y-%m-%d %H:%M:%S}")
    lines.append(f"输入目录 : {in_dir}")
    lines.append(f"输出目录 : {out_dir}")
    total_in = total_out = 0
    for r in reports:
        lines.append("")
        lines.append(f"【{r.name}】")
        lines.append(f"  行数: {r.rows_in} -> {r.rows_out}  |  "
                     f"关键字段缺失剔除 {r.dropped} 行 |  重复行剔除 {r.dups} 行")
        if r.notes:
            lines.append("  字段清洗明细:")
            for col, act, cnt in r.notes:
                lines.append(f"    - {col:<24} {act:<24} {cnt} 个")
        total_in += r.rows_in
        total_out += r.rows_out
    lines.append("")
    lines.append(f"总计: {total_in} 行 -> {total_out} 行")
    txt_path = os.path.join(out_dir, "cleaning_report.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    recs = []
    for r in reports:
        recs += [{"table": r.name, "column": "-", "action": "rows_in", "count": r.rows_in},
                 {"table": r.name, "column": "-", "action": "duplicates_removed", "count": r.dups},
                 {"table": r.name, "column": "-", "action": "rows_dropped", "count": r.dropped}]
        for col, act, cnt in r.notes:
            recs.append({"table": r.name, "column": col, "action": act, "count": cnt})
    csv_path = os.path.join(out_dir, "cleaning_report.csv")
    pd.DataFrame(recs).to_csv(csv_path, index=False, encoding="utf-8-sig")
    return txt_path, csv_path


# ---------------- 主流程 ----------------
def main():
    ap = argparse.ArgumentParser(description="电商样本数据一键清洗, 输出统一格式")
    ap.add_argument("--input-dir", default=os.path.join(BASE_DIR, "data", "raw"), help="原始数据目录")
    ap.add_argument("--output-dir", default=os.path.join(BASE_DIR, "data", "cleaned"), help="输出目录")
    ap.add_argument("--no-validate", action="store_true", help="跳过清洗后的跨表一致性校验")
    args = ap.parse_args()
    in_dir = args.input_dir if os.path.isabs(args.input_dir) else os.path.join(BASE_DIR, args.input_dir)
    out_dir = args.output_dir if os.path.isabs(args.output_dir) else os.path.join(BASE_DIR, args.output_dir)
    os.makedirs(out_dir, exist_ok=True)

    print("=" * 62)
    print("电商样本数据清洗")
    print(f"输入目录 : {in_dir}")
    print(f"输出目录 : {out_dir}")
    print("=" * 62)

    reports = []
    for name in TABLES:
        path = os.path.join(in_dir, f"{name}.csv")
        if not os.path.exists(path):
            print(f"  [跳过] 未找到 {name}.csv")
            continue
        df = read_csv_smart(path)
        missing_keys = [k for k in KEY_COLUMNS[name] if k not in df.columns]
        if missing_keys:
            print(f"  [跳过] {name}.csv 缺少主键列 {missing_keys}, 请按约定列名准备数据")
            continue
        df = ensure_columns(df, name)
        try:
            dfc, rep = CLEANERS[name](df)
        except Exception as e:
            print(f"  [失败] {name}.csv : {e}")
            continue
        dfc = reorder_columns(dfc, name)
        dfc = standardize_output_format(dfc)
        dfc.to_csv(os.path.join(out_dir, f"{name}.csv"), index=False,
                   encoding="utf-8-sig", na_rep="")
        reports.append(rep)
        print(f"  [OK] {name}.csv  {rep.rows_in} -> {rep.rows_out} 行"
              f"  (去重 {rep.dups}, 剔除 {rep.dropped})")

    if not reports:
        print("\n没有清洗任何表, 请先运行 generate_dirty_data.py 生成样本数据, 或指定 --input-dir")
        return
    txt_path, csv_path = write_reports(reports, in_dir, out_dir)
    print("\n清洗完成!")
    print(f"  文本报告 : {txt_path}")
    print(f"  CSV 报告 : {csv_path}")

    if args.no_validate:
        return
    # 跨表一致性与业务规则校验(主键/外键/格式/金额/状态)
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    try:
        import validate_ecommerce as ve
        results = ve.validate_all(out_dir)
        vpath = ve.write_report(results, out_dir)
        fails = sum(1 for x in results if x["status"] == "FAIL")
        warns = sum(1 for x in results if x["status"] == "WARN")
        print(f"\n一致性校验: {len(results)} 项  |  FAIL {fails}  |  WARN {warns}")
        print(f"  校验报告 : {vpath}")
        if fails:
            print("  [注意] 存在 FAIL 项, 详见校验报告")
    except Exception as e:
        print(f"  [跳过] 一致性校验未执行: {e}")


if __name__ == "__main__":
    main()
