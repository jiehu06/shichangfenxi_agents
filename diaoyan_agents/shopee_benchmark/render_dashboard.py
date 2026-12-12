# -*- coding: utf-8 -*-
"""
render_dashboard.py
把一次类目评估渲染成单文件 HTML 仪表盘：每个指标一条区间条 + 判定 + 判断标准，方便人工逐项核算。

输入（三选一）:
    --text page.txt --json api.json     详情页（市场分析）
    --csv result.csv --cate 100417      列表页的某个类目
    --values values.json                {指标名: 数值}

输出:
    --out dashboard.html                默认写到 <title>.html

用法:
    python render_dashboard.py --text page.txt --out dashboard.html --title "袜子 100417"
"""
import argparse
import json
import os
import sys
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import analyze_history as ah   # noqa: E402
import analyze_output as ao    # noqa: E402

DEFAULT_DB = ao.DEFAULT_DB
STATUS_CLASS = {"健康": "ok", "偏低": "low", "偏高": "high", "无数据": "na", "无基准": "na"}


def fmt(m, v):
    return ao.fmt_value(m, v)


def _short(v):
    if v is None:
        return ""
    a = abs(v)
    if a >= 10000:
        return f"{v / 10000:g}万"
    if a >= 1000:
        return f"{v / 1000:g}k"
    if a >= 10:
        return f"{v:,.0f}"
    return f"{v:g}"


def bar_geometry(value, lo, hi, pad=0.35):
    """把 值/区间 映射到 0-100 的百分比坐标"""
    if lo is None or hi is None or lo == hi:
        return None
    span = hi - lo
    d0, d1 = lo - span * pad, hi + span * pad
    if d0 < 0 <= lo:
        d0 = 0
    width = d1 - d0
    if width <= 0:
        return None
    pos = min(max(value, d0), d1) if value is not None else None
    return {
        "range_left": max(0.0, (lo - d0) / width * 100),
        "range_width": min(100.0, span / width * 100),
        "marker_left": None if pos is None else (pos - d0) / width * 100,
        "d0": d0, "d1": d1, "lo": lo, "hi": hi,
    }


def _standard_text(m):
    parts = []
    if m["rec_min"] is not None and m["rec_max"] is not None:
        parts.append(f"建议区间 {fmt(m, m['rec_min'])} ~ {fmt(m, m['rec_max'])}")
    elif m.get("rule"):
        parts.append(f"判定规则：{m['rule']}")
    else:
        parts.append("无固定基准")
    if m.get("warning"):
        parts.append(f"警戒：{m['warning']}")
    if m.get("exp_min") is not None and m.get("exp_max") is not None:
        parts.append(f"参考预判 {fmt(m, m['exp_min'])} ~ {fmt(m, m['exp_max'])}")
    return "；".join(parts)


def build_cards(details):
    groups = {}
    for d in details:
        m = d["metric"]
        g = bar_geometry(d["value"], m["rec_min"], m["rec_max"])
        groups.setdefault(m["group"], []).append({
            "name": m["name"],
            "value": fmt(m, d["value"]),
            "raw": d["value"],
            "status": d["status"],
            "cls": STATUS_CLASS.get(d["status"], "na"),
            "deviation": d["deviation"],
            "standard": _standard_text(m),
            "bar": g,
            "unit": m["unit"],
        })
    return groups


def _svg_gauge(score):
    circumference = 2 * 3.14159 * 52
    filled = max(0.0, min(100.0, score)) / 100 * circumference
    color = "#16a34a" if score >= 80 else "#65a30d" if score >= 65 else "#d97706" if score >= 50 else "#dc2626"
    return f"""
    <svg viewBox="0 0 120 120" class="gauge" aria-label="得分 {score:.0f}">
      <circle cx="60" cy="60" r="52" fill="none" stroke="#e5e7eb" stroke-width="12"/>
      <circle cx="60" cy="60" r="52" fill="none" stroke="{color}" stroke-width="12"
              stroke-linecap="round" stroke-dasharray="{filled:.1f} {circumference:.1f}"
              transform="rotate(-90 60 60)"/>
      <text x="60" y="56" text-anchor="middle" class="gauge-num">{score:.0f}</text>
      <text x="60" y="74" text-anchor="middle" class="gauge-sub">/ 100</text>
    </svg>
    """


CSS = """
* { box-sizing: border-box; }
body { margin:0; padding:28px 32px 60px; background:#f6f7f9; color:#111827;
       font-family:-apple-system,"Segoe UI","Microsoft YaHei",system-ui,sans-serif; }
h1 { font-size:22px; margin:0 0 4px; }
h2 { font-size:15px; margin:0 0 12px; display:flex; justify-content:space-between; align-items:baseline; }
h2 .sub { font-weight:400; color:#6b7280; font-size:12px; }
.meta { color:#6b7280; font-size:12px; margin-bottom:18px; }
.top { display:flex; gap:24px; align-items:center; background:#fff; border:1px solid #e5e7eb;
       border-radius:14px; padding:18px 22px; margin-bottom:18px; }
.gauge { width:110px; height:110px; flex:none; }
.gauge-num { font-size:30px; font-weight:700; fill:#111827; }
.gauge-sub { font-size:11px; fill:#6b7280; }
.verdict { font-size:20px; font-weight:700; margin-bottom:6px; }
.chips { display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; }
.chip { font-size:12px; padding:4px 10px; border-radius:999px; background:#eef2ff; color:#3730a3; }
.chip.gate { background:#fee2e2; color:#991b1b; }
.chip.pass { background:#dcfce7; color:#166534; }
section { background:#fff; border:1px solid #e5e7eb; border-radius:14px; padding:18px 20px; margin-bottom:16px; }
.cards { display:grid; grid-template-columns:repeat(auto-fill,minmax(330px,1fr)); gap:14px; }
.metric { border:1px solid #eef0f3; border-radius:10px; padding:12px 14px; background:#fcfcfd; }
.metric.low { border-left:4px solid #d97706; }
.metric.high { border-left:4px solid #dc2626; }
.metric.ok { border-left:4px solid #16a34a; }
.metric.na { border-left:4px solid #9ca3af; opacity:.75; }
.head-row { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
.name { font-weight:600; font-size:14px; }
.val { font-variant-numeric:tabular-nums; font-weight:600; }
.badge { font-size:11px; padding:2px 8px; border-radius:999px; }
.badge.ok { background:#dcfce7; color:#166534; }
.badge.low { background:#fef3c7; color:#92400e; }
.badge.high { background:#fee2e2; color:#991b1b; }
.badge.na { background:#f3f4f6; color:#4b5563; }
.bar { position:relative; height:10px; background:#eef0f3; border-radius:6px; margin:12px 0 4px; }
.bar .range { position:absolute; top:0; bottom:0; background:#bbf7d0; border-radius:6px; }
.bar .marker { position:absolute; top:-4px; width:4px; height:18px; background:#111827; border-radius:2px;
               transform:translateX(-2px); }
.bar .marker.low { background:#d97706; }
.bar .marker.high { background:#dc2626; }
.scale2 { position:relative; height:14px; font-size:10px; color:#9ca3af; }
.scale2 span { position:absolute; transform:translateX(-50%); white-space:nowrap; }
.legend { display:flex; gap:16px; font-size:11px; color:#6b7280; margin:0 0 14px 2px; }
.legend i { display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:5px; }
.std { font-size:12px; color:#4b5563; margin-top:10px; line-height:1.55; }
.std b { color:#111827; }
.judge { font-size:12px; margin-top:6px; color:#374151; }
.judge b { color:#111827; }
.gates { display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); gap:10px; }
.gate-row { display:flex; gap:10px; align-items:flex-start; font-size:13px; padding:8px 10px;
            border:1px solid #fee2e2; background:#fff7f7; border-radius:8px; }
.gate-row.pass { border-color:#dcfce7; background:#f7fdf9; }
.dot { width:8px; height:8px; border-radius:50%; margin-top:5px; flex:none; background:#dc2626; }
.dot.pass { background:#16a34a; }
footer { color:#9ca3af; font-size:11px; margin-top:24px; }
.toolbar { margin-bottom:14px; font-size:12px; color:#4b5563; }
@media print { body { background:#fff; } section,.top { break-inside:avoid; } }
"""

JS = """
function toggleBad(checkbox) {
  document.querySelectorAll('.metric').forEach(function (el) {
    var bad = el.classList.contains('low') || el.classList.contains('high') || el.classList.contains('na');
    el.style.display = (checkbox.checked && !bad) ? 'none' : '';
  });
}
"""


def render(title, groups, score, verdict, chips, gates, meta):
    cards_html = []
    for group, items in groups.items():
        ok = sum(1 for x in items if x["status"] == "健康")
        cards = []
        for it in items:
            if it["bar"]:
                b = it["bar"]
                marker_cls = it["cls"] if it["cls"] in ("low", "high") else ""
                marker = (f'<div class="marker {marker_cls}" style="left:{b["marker_left"]:.1f}%"></div>'
                          if b["marker_left"] is not None else "")
                bar = (f'<div class="bar"><div class="range" style="left:{b["range_left"]:.1f}%;'
                       f'width:{b["range_width"]:.1f}%"></div>{marker}</div>'
                       f'<div class="scale2">'
                       f'<span style="left:{b["range_left"]:.1f}%">{_short(b["lo"])}</span>'
                       f'<span style="left:{b["range_left"] + b["range_width"]:.1f}%">'
                       f'{_short(b["hi"])}</span></div>')
            else:
                bar = '<div class="scale2" style="margin-top:10px;text-align:left">该指标无固定区间，仅展示数值</div>'
            cards.append(f"""
      <article class="metric {it['cls']}">
        <div class="head-row"><span class="name">{it['name']}</span>
          <span class="val">{it['value']}</span></div>
        {bar}
        <div class="std"><b>判断标准</b> {it['standard']}</div>
        <div class="judge"><b>判定</b> {it['status']} · {it['deviation']}</div>
      </article>""")
        cards_html.append(f"""
    <section>
      <h2>{group}<span class="sub">{len(items)} 项 · 健康 {ok}</span></h2>
      <div class="cards">{''.join(cards)}</div>
    </section>""")

    gate_html = []
    for gid, rule in ao.GATE_TEXT.items():
        hit = gid in gates
        gate_html.append(f"""
      <div class="gate-row {'pass' if not hit else ''}">
        <span class="dot {'pass' if not hit else ''}"></span>
        <div><b>{gid}</b> {'触发' if hit else '通过'} — {rule}</div>
      </div>""")

    chip_html = "".join(f'<span class="chip">{c}</span>' for c in chips)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · 投入评估</title>
<style>{CSS}</style></head>
<body>
  <h1>{title}</h1>
  <div class="meta">{meta}</div>

  <div class="top">
    {_svg_gauge(score)}
    <div>
      <div class="verdict">{verdict}</div>
      <div class="chips">{chip_html}</div>
    </div>
  </div>

  <section>
    <h2>一票否决<span class="sub">任一触发即不建议进入</span></h2>
    <div class="gates">{''.join(gate_html)}</div>
  </section>

  <div class="toolbar">
    <label><input type="checkbox" onchange="toggleBad(this)"> 只看未达标/缺数据</label>
  </div>

  <div class="legend">
    <span><i style="background:#bbf7d0"></i>建议区间</span>
    <span><i style="background:#111827"></i>当前值</span>
    <span><i style="background:#d97706"></i>偏低</span>
    <span><i style="background:#dc2626"></i>偏高</span>
    <span><i style="background:#9ca3af"></i>无数据/无基准</span>
  </div>

  {''.join(cards_html)}

  <footer>
    分数 = 0.75 × 指标健康度 + 0.25 × 趋势健康度 − 结构扣分；硬门槛触发时封顶 45。<br>
    绿色区间为建议区间，黑色竖线为当前值，橙色/红色表示低于/高于区间。<br>
    生成时间 {datetime.now():%Y-%m-%d %H:%M:%S}
  </footer>
  <script>{JS}</script>
</body></html>"""


def collect_inputs(args):
    benchmarks = ao.load_benchmarks(args.db)
    values, meta_note = {}, ""
    if args.text:
        with open(args.text, encoding="utf-8", errors="replace") as f:
            parsed = ah.parse_text(f.read())
        values.update(ah.to_metric_values(parsed))
        meta_note = f"来源：{args.text}"
    if args.json:
        with open(args.json, encoding="utf-8") as f:
            values.update(ah.collect_api_values(json.load(f)))
        meta_note += ("；" if meta_note else "来源：") + args.json
    if args.csv:
        rows = ao.load_rows(args.csv)
        row = ao.pick_row(rows, args.cate, args.name)
        if not row:
            raise SystemExit(f"没找到类目 cate={args.cate} name={args.name}")
        values.update(ao.values_from_shopdora(row))
        meta_note = f"来源：{args.csv} · {row.get('cateChName') or row.get('cateName')}"
    if args.values:
        with open(args.values, encoding="utf-8") as f:
            values.update(ao.values_from_json(json.load(f)))
        meta_note = f"来源：{args.values}"
    return benchmarks, values, meta_note


def main():
    ap = argparse.ArgumentParser(description="生成类目投入评估仪表盘(单文件 HTML)")
    ap.add_argument("--text", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--cate", default=None)
    ap.add_argument("--name", default=None)
    ap.add_argument("--values", default=None)
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--title", default="类目投入评估")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if not any([args.text, args.json, args.csv, args.values]):
        ap.error("需要 --text / --json / --csv / --values 之一")

    benchmarks, values, meta_note = collect_inputs(args)
    if not values:
        print("[失败] 没解析出指标")
        return 2

    base = ao.evaluate(values, benchmarks)
    if args.text:
        # 详情页有趋势与结构扣分, 用详情页模型
        with open(args.text, encoding="utf-8", errors="replace") as f:
            parsed = ah.parse_text(f.read())
        res = ah.analyze(parsed, benchmarks, values)
        score, verdict, gates = res["score"], res["verdict"], res["gates"]
        chips = [f"指标健康度 {res['base']['score'] * 100:.0f}",
                 f"趋势健康度 {res['trend'] * 100:.0f}" + ("" if res["has_trend"] else "(中性)"),
                 f"结构扣分 -{res['penalty']}"]
        details = res["base"]["details"]
    else:
        score, verdict, gates = base["score"] * 100, base["verdict"], base["triggered"]
        chips = [f"加权得分 {score:.0f}", f"覆盖 {base['coverage']}/{base['total']}"]
        details = base["details"]

    groups = build_cards(details)
    meta = (f"{meta_note}<br>指标 {len(details)} 项，有数据 {sum(1 for d in details if d['value'] is not None)} 项"
            f" · 基准库 {os.path.basename(args.db)}")
    html = render(args.title, groups, score, verdict, chips, gates, meta)

    out = args.out or "dashboard.html"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[OK] 仪表盘 -> {out}")
    print(f"     总分 {score:.0f}/100 · {verdict} · 指标 {len(details)} 项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
