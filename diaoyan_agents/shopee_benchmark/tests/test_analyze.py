# -*- coding: utf-8 -*-
"""
测试: 输出分析器(字段换算 / 逐指标判定 / 否决 / 得分 / 报告)。

运行(在 shopee_benchmark 目录下):
    python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import analyze_output as ao   # noqa: E402
import build_benchmark as bb  # noqa: E402


class TestAnalyzer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = os.path.join(cls.tmp.name, "bench.db")
        bb.build(cls.db, None)
        cls.bench = ao.load_benchmarks(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_shopdora_field_scaling(self):
        row = {
            "sales": "51087",
            "avgMonthSales": "98",
            "salesAmount": "63889973000",
            "avgPrice": "2248115",
            "avgRate": "48",
            "shopConcentration": "7041",
            "newSalesPercent": "6",
        }
        values = ao.values_from_shopdora(row)
        self.assertEqual(values["monthly_sales"], 51087)
        self.assertEqual(values["monthly_avg_sales"], 98)
        self.assertAlmostEqual(values["monthly_revenue"], 638899.73, places=2)
        self.assertAlmostEqual(values["avg_price"], 22.48115, places=4)
        self.assertAlmostEqual(values["avg_rating"], 4.8, places=4)
        self.assertAlmostEqual(values["seller_concentration"], 70.41, places=4)
        self.assertAlmostEqual(values["new_sales_ratio"], 0.06, places=4)

    def test_classify_and_deviation(self):
        self.assertEqual(ao.classify(None, 1, 2), "无数据")
        self.assertEqual(ao.classify(0.5, 1, 2), "偏低")
        self.assertEqual(ao.classify(1.5, 1, 2), "健康")
        self.assertEqual(ao.classify(3, 1, 2), "偏高")
        self.assertIn("低于下限", ao.deviation(0.5, 1, 2))
        self.assertIn("高于上限", ao.deviation(3, 1, 2))
        self.assertEqual(ao.deviation(1.5, 1, 2), "区间内")

    def test_gates(self):
        bad = {
            "monthly_revenue": 50000, "head_sales_ratio": 96, "new_sales_ratio": 0.5,
            "avg_price": 9, "avg_rating": 4.1,
        }
        hit = ao.evaluate_gates(bad)
        self.assertTrue(hit["G1"])
        self.assertTrue(hit["G2"])
        self.assertTrue(hit["G3"])
        self.assertTrue(hit["G5"])
        self.assertTrue(hit["G6"])

        ok = {
            "monthly_revenue": 500000, "head_sales_ratio": 50, "new_sales_ratio": 5,
            "avg_price": 40, "avg_rating": 4.6,
        }
        self.assertFalse(any(ao.evaluate_gates(ok).values()))

    def test_evaluate_verdict(self):
        healthy = {
            "monthly_sales": 300000, "monthly_revenue": 600000, "monthly_avg_sales": 150,
            "monthly_avg_revenue": 300, "avg_price": 35, "avg_rating": 4.5,
            "avg_review_count": 30, "avg_like_count": 1500, "seller_count": 300,
            "seller_concentration": 40, "brand_count": 300, "brand_concentration": 5,
            "cross_border_ratio": 12, "head_sales_ratio": 45, "head_avg_sales": 3000,
            "head_avg_revenue": 8000, "head_avg_price": 35, "new_sales_ratio": 4,
            "new_avg_sales": 500, "new_avg_revenue": 2000,
        }
        res = ao.evaluate(healthy, self.bench)
        self.assertEqual(res["triggered"], [])
        self.assertGreaterEqual(res["score"], 0.75)
        self.assertEqual(res["verdict"], "值得投入")

        bad = dict(healthy, monthly_revenue=10000)
        res2 = ao.evaluate(bad, self.bench)
        self.assertEqual(res2["verdict"], "放弃")
        self.assertIn("G1", res2["triggered"])

    def test_coverage_counts_missing(self):
        res = ao.evaluate({"monthly_revenue": 600000}, self.bench)
        self.assertEqual(res["total"], len(self.bench))
        self.assertEqual(res["coverage"], 1)

    def test_report_sections(self):
        res = ao.evaluate({"monthly_revenue": 600000, "avg_price": 9}, self.bench)
        text = ao.report_markdown("测试类目（1）", {}, res)
        self.assertIn("## 一票否决", text)
        self.assertIn("## 指标明细", text)
        self.assertIn("测试类目", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
