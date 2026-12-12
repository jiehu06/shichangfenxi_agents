# -*- coding: utf-8 -*-
"""
单元测试: 覆盖清洗规则与跨表校验的关键回归点。

运行:
    python -m unittest discover -s tests -v        # 在 data_clean 目录下
"""
import os
import sys
import tempfile
import unittest

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import clean_ecommerce as ce          # noqa: E402
import generate_dirty_data as gen     # noqa: E402
import validate_ecommerce as ve       # noqa: E402

TODAY = pd.Timestamp.now().normalize()


def clean(name, df):
    """与 main() 相同的单表清洗流程"""
    df = gen.strip_internal(df)
    df = ce.ensure_columns(df, name)
    out, _ = ce.CLEANERS[name](df)
    out = ce.reorder_columns(out, name)
    return ce.standardize_output_format(out)


def order_row(**kw):
    row = {"order_id": "O1", "user_id": "U1", "product_id": "P1",
           "order_time": "2024-01-01 00:00:00", "pay_time": "2024-01-02 00:00:00",
           "ship_time": "2024-01-03 00:00:00", "receive_time": "2024-01-04 00:00:00",
           "origin_price": "100.00", "pay_price": "90.00", "quantity": 1, "status": "已完成"}
    row.update(kw)
    return row


class TestFutureTime(unittest.TestCase):
    def test_orders_future_times_clipped(self):
        df = pd.DataFrame([order_row(
            order_time="2031-05-01 00:00:00", pay_time="2031-05-02 00:00:00",
            ship_time="2031-05-03 00:00:00", receive_time="2031-05-04 00:00:00")])
        out = clean("orders", df)
        for col in ("order_time", "pay_time", "ship_time", "receive_time"):
            self.assertLessEqual(pd.to_datetime(out.loc[0, col]), TODAY, col)

    def test_payments_future_time_clipped(self):
        df = pd.DataFrame([{"payment_id": "PAY1", "order_id": "O1", "pay_method": "支付宝",
                            "pay_amount": "100.00", "refund_amount": "0",
                            "pay_time": "2031-05-01 00:00:00"}])
        out = clean("payments", df)
        self.assertLessEqual(pd.to_datetime(out.loc[0, "pay_time"]), TODAY)

    def test_logistics_future_time_clipped(self):
        df = pd.DataFrame([{"logistics_id": "L1", "order_id": "O1", "express_company": "SF",
                            "tracking_no": "SF123", "ship_time": "2031-05-01 00:00:00",
                            "sign_time": "2031-05-03 00:00:00", "address": "上海"}])
        out = clean("logistics", df)
        self.assertLessEqual(pd.to_datetime(out.loc[0, "ship_time"]), TODAY)
        self.assertLessEqual(pd.to_datetime(out.loc[0, "sign_time"]), TODAY)

    def test_reviews_future_time_clipped(self):
        df = pd.DataFrame([{"review_id": "R1", "order_id": "O1", "user_id": "U1",
                            "product_id": "P1", "rating": 5, "review_text": "很好",
                            "review_time": "2031-05-01 00:00:00"}])
        out = clean("reviews", df)
        self.assertLessEqual(pd.to_datetime(out.loc[0, "review_time"]), TODAY)


class TestCategory(unittest.TestCase):
    def test_category_inferred_from_name(self):
        df = pd.DataFrame([
            {"product_id": "P1", "product_name": "手机", "category": None,
             "brand": "华为", "price": "100", "stock": 1, "status": "上架"},
            {"product_id": "P2", "product_name": "蓝牙耳机", "category": "unknown",
             "brand": "华为", "price": "100", "stock": 1, "status": "上架"},
            {"product_id": "P3", "product_name": "连衣裙", "category": "女装类",
             "brand": "华为", "price": "100", "stock": 1, "status": "上架"},
            {"product_id": "P4", "product_name": "神秘商品", "category": None,
             "brand": "华为", "price": "100", "stock": 1, "status": "上架"},
        ])
        out = clean("products", df).set_index("product_id")["category"]
        self.assertEqual(out["P1"], "手机")
        self.assertEqual(out["P2"], "数码配件")
        self.assertEqual(out["P3"], "女装")
        self.assertEqual(out["P4"], "未知")

    def test_category_not_silently_other(self):
        df = pd.DataFrame([{"product_id": "P1", "product_name": "连衣裙", "category": None,
                            "brand": "华为", "price": "100", "stock": 1, "status": "上架"}])
        out = clean("products", df)
        self.assertNotEqual(out.loc[0, "category"], "其他")


class TestPaymentRefund(unittest.TestCase):
    def test_refund_over_pay_is_clamped_and_flagged(self):
        df = pd.DataFrame([
            {"payment_id": "A", "order_id": "O1", "pay_method": "支付宝",
             "pay_amount": "100.00", "refund_amount": "900.00", "pay_time": "2024-01-01 00:00:00"},
            {"payment_id": "B", "order_id": "O2", "pay_method": "微信",
             "pay_amount": "100.00", "refund_amount": "20.00", "pay_time": "2024-01-01 00:00:00"},
        ])
        out = clean("payments", df).set_index("payment_id")
        self.assertEqual(float(out.loc["A", "refund_amount"]), 100.0)
        self.assertEqual(int(out.loc["A", "refund_anomaly"]), 1)
        self.assertEqual(float(out.loc["B", "refund_amount"]), 20.0)
        self.assertEqual(int(out.loc["B", "refund_anomaly"]), 0)


class TestReviewConflict(unittest.TestCase):
    def test_positive_words_on_low_rating_flagged(self):
        texts = {
            "R1": ("性价比高", 1, 1),
            "R2": ("质量不错", 2, 1),
            "R3": ("物流很快", 1, 1),
            "R4": ("值得购买", 1, 1),
            "R5": ("不太满意", 1, 0),
            "R6": ("差评，不推荐", 2, 0),
            "R7": ("一般", 1, 0),
            "R8": ("性价比高", 5, 0),
        }
        df = pd.DataFrame([
            {"review_id": rid, "order_id": "O1", "user_id": "U1", "product_id": "P1",
             "rating": rating, "review_text": text, "review_time": "2024-01-01 00:00:00"}
            for rid, (text, rating, _) in texts.items()
        ])
        out = clean("reviews", df).set_index("review_id")
        for rid, (_, _, expected) in texts.items():
            self.assertEqual(int(out.loc[rid, "rating_text_conflict"]), expected, rid)


class TestOrderStatus(unittest.TestCase):
    def test_status_downgraded_when_time_missing(self):
        df = pd.DataFrame([order_row(ship_time=None, receive_time=None, status="已完成")])
        out = clean("orders", df)
        self.assertEqual(out.loc[0, "status"], "已支付")

    def test_unknown_status_inferred_from_time(self):
        df = pd.DataFrame([order_row(status="处理中")])
        out = clean("orders", df)
        self.assertEqual(out.loc[0, "status"], "已完成")

    def test_price_conflict_kept_and_flagged(self):
        df = pd.DataFrame([order_row(origin_price="100.00", pay_price="120.00")])
        out = clean("orders", df)
        self.assertEqual(float(out.loc[0, "pay_price"]), 120.0)
        self.assertEqual(int(out.loc[0, "price_conflict"]), 1)


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        users = gen.gen_users(30)
        products = gen.gen_products(20)
        orders = gen.gen_orders(60, users, products)
        tables = {
            "users": users,
            "products": products,
            "orders": orders,
            "behaviors": gen.gen_behaviors(30, users, products),
            "reviews": gen.gen_reviews(12, orders),
            "payments": gen.gen_payments(10, orders),
            "logistics": gen.gen_logistics(10, orders),
            "merchants": gen.gen_merchants(5),
        }
        cls.tables = {name: clean(name, df) for name, df in tables.items()}
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out_dir = cls.tmp.name
        cls._write(cls.tables)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def _write(cls, tables):
        for name, df in tables.items():
            df.to_csv(os.path.join(cls.out_dir, f"{name}.csv"), index=False,
                      encoding="utf-8-sig", na_rep="")

    def test_pipeline_validation_has_no_fail(self):
        results = ve.validate_all(self.out_dir)
        fails = [r for r in results if r["status"] == "FAIL"]
        self.assertEqual(fails, [], fails)

    def test_foreign_keys_resolve(self):
        orders = self.tables["orders"]
        for child in ("reviews", "payments", "logistics"):
            col = self.tables[child]["order_id"]
            self.assertTrue(col.isin(orders["order_id"]).all(), child)

    def test_no_future_times_any_table(self):
        for name, df in self.tables.items():
            for col in [c for c in df.columns if c.endswith("_time")]:
                ts = pd.to_datetime(df[col], errors="coerce")
                self.assertFalse((ts > TODAY).any(), f"{name}.{col}")

    def test_payment_amount_matches_order(self):
        pay = self.tables["payments"]
        orders = self.tables["orders"].set_index("order_id")
        grouped = pd.to_numeric(pay["pay_amount"]).groupby(pay["order_id"]).sum()
        for oid, amount in grouped.items():
            self.assertAlmostEqual(amount, float(orders.loc[oid, "pay_price"]), places=2)

    def test_orphan_foreign_key_is_reported(self):
        broken = dict(self.tables)
        broken["payments"] = broken["payments"].copy()
        broken["payments"].loc[broken["payments"].index[0], "order_id"] = "O00000000"
        with tempfile.TemporaryDirectory() as d:
            for name, df in broken.items():
                df.to_csv(os.path.join(d, f"{name}.csv"), index=False,
                          encoding="utf-8-sig", na_rep="")
            results = ve.validate_all(d)
        fk = [r for r in results if "payments.order_id ->" in r["check"]]
        self.assertTrue(fk)
        self.assertEqual(fk[0]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main(verbosity=2)
