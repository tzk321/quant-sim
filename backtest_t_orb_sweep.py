#!/usr/bin/env python3
# ORB 参数稳定性：1 分钟(5 天) + 5 分钟(22 天) 两套数据同时看
import json, os, sys
sys.path.insert(0, "/root/amcp/sim")
from backtest_t_sweep import get_data
from backtest_t import by_day
from backtest_t_alts import sim_day
from backtest_t_orb5 import sina_k

C5 = "/root/amcp/sim/backtest_t_data5.json"
codes = ["002050", "002261", "601138", "600584", "600460", "002156", "600031", "002185",
         "300433", "002241", "002049", "601689", "600111", "000970", "300224", "000807", "601899"]
holds = {"002050": 100, "600031": 100, "002185": 200}
d1 = get_data(codes)
if os.path.exists(C5):
    d5 = json.load(open(C5))
else:
    d5 = {}
    for c in codes:
        b = sina_k(c, 5, 1023)
        if b: d5[c] = b
    json.dump(d5, open(C5, "w"))

def sim(bars, cfg, qty):
    days = by_day(bars); tot = 0.0; n = 0; w = 0; prev = None
    for d in sorted(days):
        p, info = sim_day(days[d], cfg, qty, prev)
        prev = days[d][-1]["c"]
        if info:
            tot += p; n += 1; w += 1 if p > 0 else 0
    return tot, n, w

base = dict(strat="orb", force_hm="14:50", exit_dev=0.003, sigma_win=30, band_k=1.0,
            band_min=0.008, band_max=0.03, rsi_hi=72, rsi_lo=28, gap_bias=True)
rows = []
for bk in [0.001, 0.002, 0.003, 0.005]:
    for stop in [0.006, 0.008, 0.012, 0.02, 0.03]:
        cfg = {**base, "orb_buf": bk, "stop_pct": stop}
        c1 = {**cfg, "min_bars": 30, "or_min": 30}
        c5 = {**cfg, "min_bars": 6, "or_min": 6}
        t1 = n1 = w1 = 0; t5 = n5 = w5 = 0
        for c, bars in d1.items():
            p, n, w = sim(bars, c1, holds.get(c, 100)); t1 += p; n1 += n; w1 += w
        for c, bars in d5.items():
            p, n, w = sim(bars, c5, holds.get(c, 100)); t5 += p; n5 += n; w5 += w
        rows.append({"buf": bk, "stop": stop, "d1": round(t1, 2), "n1": n1, "w1": w1,
                     "d5": round(t5, 2), "n5": n5, "w5": w5})
        print("buf", bk, "stop", stop, "| 1m pnl", round(t1, 2), "n", n1, "win", w1,
              "| 5m pnl", round(t5, 2), "n", n5, "win", w5)
json.dump(rows, open("/root/amcp/sim/backtest_t_orb_sweep.json", "w"), ensure_ascii=False, indent=1)
