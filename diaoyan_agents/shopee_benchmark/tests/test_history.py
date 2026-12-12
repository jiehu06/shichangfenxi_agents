# -*- coding: utf-8 -*-
"""
测试: 详情页解析 + 0-100 进入评分。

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

import analyze_history as ah  # noqa: E402
import analyze_output as ao   # noqa: E402
import build_benchmark as bb  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "history_100417.txt")


class TestHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = os.path.join(cls.tmp.name, "bench.db")
        bb.build(cls.db, None)
        cls.bench = ao.load_benchmarks(cls.db)
        with open(FIXTURE, encoding="utf-8") as f:
            cls.raw = f.read()
        cls.parsed = ah.parse_text(cls.raw)
        cls.values = ah.to_metric_values(cls.parsed)
        cls.res = ah.analyze(cls.parsed, cls.bench, cls.values)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_parse_category(self):
        c = self.parsed["category"]
        self.assertEqual(c["样本数"], 1964)
        self.assertEqual(c["卖家数"], 452)
        self.assertEqual(c["月销量"], 272400)
        self.assertAlmostEqual(c["月销售额"], 590390.11, places=2)
        self.assertAlmostEqual(c["平均价格"], 31.21, places=2)
        self.assertAlmostEqual(c["卖家集中度"], 37.43, places=2)
        self.assertAlmostEqual(c["品牌集中度"], 3.70, places=2)

    def test_parse_head_and_new(self):
        h, n = self.parsed["head"], self.parsed["new"]
        self.assertEqual(h["样本数"], 30)
        self.assertEqual(h["月销量"], 118200)
        self.assertAlmostEqual(h["头部销量占比"], 43.42, places=2)
        self.assertEqual(n["数量"], 16)
        self.assertEqual(n["月销量"], 11600)
        self.assertAlmostEqual(n["月销量占比"], 4.42, places=2)

    def test_derived_metrics(self):
        v = self.values
        self.assertAlmostEqual(v["monthly_avg_sales"], 272400 / 1964, places=1)
        self.assertAlmostEqual(v["head_avg_sales"], 118200 / 30, places=1)
        self.assertAlmostEqual(v["new_avg_sales"], 11600 / 16, places=1)
        self.assertAlmostEqual(v["new_product_ratio"], 16 / 1964 * 100, places=2)

    def test_score_has_no_gate(self):
        self.assertEqual(self.res["gates"], [])
        self.assertGreaterEqual(self.res["score"], 60)
        self.assertIn("进入", self.res["verdict"])

    def test_small_pool_triggers_g1(self):
        raw = self.raw.replace("R$590,390.11", "R$50,000.00")
        parsed = ah.parse_text(raw)
        res = ah.analyze(parsed, self.bench, ah.to_metric_values(parsed))
        self.assertIn("G1", res["gates"])
        self.assertLessEqual(res["score"], 45)
        self.assertIn("不建议", res["verdict"])

    def test_report_contains_score(self):
        text = ah.report("袜子（100417）", self.parsed, self.res)
        self.assertIn("总分", text)
        self.assertIn("100417", text)
        self.assertIn("关键指标", text)

    def test_api_growth_enriches_trend(self):
        payload = {"data": {"salesGrowthRate": 2000, "salesAmountGrowthRate": -1000,
                            "newNum": 16}}
        vals = ah.collect_api_values(payload)
        self.assertAlmostEqual(vals["monthly_sales_growth"], 20.0)
        self.assertAlmostEqual(vals["monthly_revenue_growth"], -10.0)
        self.assertEqual(vals["new_product_count"], 16)

        merged = dict(self.values)
        merged.update(vals)
        res = ah.analyze(self.parsed, self.bench, merged)
        self.assertTrue(res["has_trend"])
        self.assertNotEqual(res["trend"], 0.6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
