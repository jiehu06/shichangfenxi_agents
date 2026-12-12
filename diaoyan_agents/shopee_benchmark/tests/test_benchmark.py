# -*- coding: utf-8 -*-
"""
单元测试: 校验基准数据库的结构、数据完整性与判定逻辑。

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

import build_benchmark as bb  # noqa: E402


class TestBenchmarkDB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = os.path.join(cls.tmp.name, "bench.db")
        cls.csv_dir = os.path.join(cls.tmp.name, "csv")
        bb.build(cls.db, cls.csv_dir)
        cls.report = bb.load_report(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_metric_count_and_groups(self):
        self.assertEqual(len(self.report), 31)
        groups = {r["分组"] for r in self.report}
        self.assertEqual(groups, {"需求指标", "竞争指标", "波动指标"})
        self.assertEqual(sum(1 for r in self.report if r["分组"] == "需求指标"), 11)
        self.assertEqual(sum(1 for r in self.report if r["分组"] == "竞争指标"), 6)
        self.assertEqual(sum(1 for r in self.report if r["分组"] == "波动指标"), 14)

    def test_recommended_ranges_are_ordered(self):
        for r in self.report:
            lo, hi = r["建议下限"], r["建议上限"]
            if lo is not None and hi is not None:
                self.assertLessEqual(lo, hi, f"{r['指标']} 区间倒置")

    def test_expected_ranges_are_ordered_and_overlap(self):
        for r in self.report:
            lo, hi = r["预判下限"], r["预判上限"]
            if lo is None or hi is None:
                continue
            self.assertLessEqual(lo, hi, f"{r['指标']} 预判区间倒置")
            rlo, rhi = r["建议下限"], r["建议上限"]
            if rlo is not None and rhi is not None:
                self.assertTrue(max(lo, rlo) <= min(hi, rhi),
                                f"{r['指标']} 预判区间与建议区间不相交")

    def test_every_metric_has_value_row(self):
        ids = {r["指标ID"] for r in self.report}
        self.assertEqual(len(ids), 31)
        self.assertFalse(any(r["状态"] != "待填" for r in self.report))

    def test_gates(self):
        import sqlite3
        conn = sqlite3.connect(self.db)
        gates = conn.execute("SELECT COUNT(*) FROM gates").fetchone()[0]
        conn.close()
        self.assertEqual(gates, 6)

    def test_evaluate_gates(self):
        healthy = {
            "monthly_revenue": 500000, "head_sales_ratio": 30, "new_sales_ratio": 10,
            "head_avg_review_count": 300, "new_avg_review_count": 60,
            "avg_price": 40, "avg_rating": 4.5,
        }
        self.assertFalse(any(bb.evaluate_gates(healthy).values()))

        bad = dict(healthy)
        bad["monthly_revenue"] = 20000
        bad["head_sales_ratio"] = 96
        bad["new_sales_ratio"] = 0.5
        bad["head_avg_review_count"] = 900
        bad["new_avg_review_count"] = 200
        bad["avg_price"] = 9
        bad["avg_rating"] = 3.5
        self.assertTrue(all(bb.evaluate_gates(bad).values()))

        # 缺数据不应误触发否决
        self.assertFalse(any(bb.evaluate_gates({}).values()))

    def test_classify(self):
        self.assertEqual(bb.classify(None, 10, 20), "待填")
        self.assertEqual(bb.classify(5, 10, 20), "偏低")
        self.assertEqual(bb.classify(15, 10, 20), "健康")
        self.assertEqual(bb.classify(25, 10, 20), "偏高")
        self.assertEqual(bb.classify(25, None, None), "健康")

    def test_set_actual_updates_status(self):
        bb.set_actual(self.db, "monthly_sales", 300000)
        bb.set_actual(self.db, "monthly_revenue", 50000)
        report = {r["指标ID"]: r for r in bb.load_report(self.db)}
        self.assertEqual(report["monthly_sales"]["状态"], "健康")
        self.assertEqual(report["monthly_revenue"]["状态"], "偏低")
        # 还原, 避免影响其他用例
        bb.set_actual(self.db, "monthly_sales", None)
        bb.set_actual(self.db, "monthly_revenue", None)

    def test_csv_export(self):
        for name in ("metrics.csv", "category_values.csv", "gates.csv"):
            path = os.path.join(self.csv_dir, name)
            self.assertTrue(os.path.exists(path), name)
            with open(path, encoding="utf-8-sig") as f:
                self.assertGreater(len(f.read().splitlines()), 1, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
