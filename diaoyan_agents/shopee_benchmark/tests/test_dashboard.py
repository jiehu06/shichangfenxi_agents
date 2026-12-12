# -*- coding: utf-8 -*-
"""
测试: 仪表盘渲染(结构完整性 / 条形几何 / 内容覆盖)。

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

import analyze_history as ah     # noqa: E402
import analyze_output as ao      # noqa: E402
import build_benchmark as bb     # noqa: E402
import render_dashboard as rd    # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "history_100417.txt")


class TestDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db = os.path.join(cls.tmp.name, "b.db")
        bb.build(db, None)
        cls.bench = ao.load_benchmarks(db)
        with open(FIXTURE, encoding="utf-8") as f:
            parsed = ah.parse_text(f.read())
        values = ah.to_metric_values(parsed)
        res = ah.analyze(parsed, cls.bench, values)
        groups = rd.build_cards(res["base"]["details"])
        cls.html = rd.render("测试类目（100417）", groups, res["score"], res["verdict"],
                             ["指标健康度 98"], res["gates"], "来源：fixture")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_metric_cards_complete(self):
        self.assertEqual(self.html.count('class="metric'), 31)

    def test_contains_standards_and_verdicts(self):
        self.assertIn("判断标准", self.html)
        self.assertIn("判定", self.html)
        self.assertIn("建议区间", self.html)
        self.assertIn("一票否决", self.html)
        self.assertIn("优先进入", self.html)

    def test_contains_all_gates(self):
        for gid in ("G1", "G2", "G3", "G4", "G5", "G6"):
            self.assertIn(gid, self.html)

    def test_self_contained_no_network(self):
        self.assertNotIn("http://", self.html)
        self.assertNotIn("https://", self.html)

    def test_bar_geometry(self):
        g = rd.bar_geometry(50, 10, 100)
        self.assertGreaterEqual(g["marker_left"], 0)
        self.assertLessEqual(g["marker_left"], 100)
        self.assertGreater(g["range_width"], 0)
        # 低于区间时标记被夹在左边界内
        low = rd.bar_geometry(0, 10, 100)
        self.assertGreaterEqual(low["marker_left"], 0)
        self.assertIsNone(rd.bar_geometry(1, None, None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
