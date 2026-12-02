#!/usr/bin/env python3
# 算法复核：ORB 做T 的多组核对
#  1) 有无未来函数/数据对齐  2) 按日盈亏、最大回撤、最差单日  3) 去 top2 股票后的收益
#  4) 加过滤：OR 区间宽度、突破放量、是否回区间即走
import json, statistics, sys
sys.path.insert(0, "/root/amcp/sim")
from backtest_t import by_day, fee
from backtest_t_sweep import get_data

d1 = get_data(["002050", "002261", "601138", "600584", "600460", "002156", "600031", "002185",
               "300433", "002241", "002049", "601689", "600111", "000970", "300224", "000807", "601899"])
d5 = json.load(open("/root/amcp/sim/backtest_t_data5.json", encoding="utf-8"))

def pnl_of(side, px, xp, q):
    if side == "long":
        return (xp - px) * q - fee("buy", px * q) - fee("sell", xp * q)
    return (px - xp) * q - fee("sell", px * q) - fee("buy", xp * q)

def sim_day(bars, cfg, qty):
    """bars: 当日 5/1 分钟 K。只用 bar i 之前的数据决第 i+1 根开盘单。"""
    if len(bars) < cfg["min_bars"] + 5:
        return None
    orb = bars[:cfg["or_min"]]
    orh = max(b["h"] for b in orb); orl = min(b["l"] for b in orb)
    orw = (orh - orl) / ((orh + orl) / 2)
    if cfg.get("or_width_min") and orw < cfg["or_width_min"]:
        return None
    vol_avg = statistics.mean(b["v"] for b in orb) or 1
    vnum = vden = 0.0
    pos = None
    for i, b in enumerate(bars):
        vnum += (b["h"] + b["l"] + b["c"]) / 3 * b["v"]; vden += b["v"]
        vwap = vnum / vden if vden else b["c"]
        hm = b["t"][11:16]
        dev = b["c"] / vwap - 1
        if pos:
            side, px, q = pos["side"], pos["px"], pos["q"]
            hit = None
            if side == "long":
                if b["l"] <= px * (1 - cfg["stop_pct"]):
                    hit = (px * (1 - cfg["stop_pct"]), "stop")
                elif cfg.get("exit_back_in") and b["c"] < orh:
                    hit = (b["c"], "back_in_or")
                elif hm >= cfg["force_hm"]:
                    hit = (b["c"], "eod")
            else:
                if b["h"] >= px * (1 + cfg["stop_pct"]):
                    hit = (px * (1 + cfg["stop_pct"]), "stop")
                elif cfg.get("exit_back_in") and b["c"] > orl:
                    hit = (b["c"], "back_in_or")
                elif hm >= cfg["force_hm"]:
                    hit = (b["c"], "eod")
            if hit:
                xp, why = hit
                return {"side": side, "pnl": round(pnl_of(side, px, xp, q), 2), "why": why,
                        "hm_in": pos["hm"], "hm_out": hm}
        if pos or i < cfg["min_bars"] or hm >= cfg["no_new_after"]:
            continue
        if i + 1 >= len(bars):
            break
        nxt = bars[i + 1]
        buf = cfg["orb_buf"]
        vol_ok = (b["v"] >= cfg.get("vol_mult", 0) * vol_avg) if cfg.get("vol_filter") else True
        if b["c"] > orh * (1 + buf) and dev > 0 and vol_ok:
            pos = {"side": "long", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
        elif b["c"] < orl * (1 - buf) and dev < 0 and vol_ok:
            pos = {"side": "short", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
    return None

def run(data, cfg, qty=100):
    days = {}
    per = {}
    n = w = 0
    for c, bars in data.items():
        by = by_day(bars); prev = None
        for d in sorted(by):
            r = sim_day(by[d], cfg, qty)
            prev = by[d][-1]["c"]
            if r:
                days[d] = round(days.get(d, 0) + r["pnl"], 2)
                per[c] = round(per.get(c, 0) + r["pnl"], 2)
                n += 1; w += 1 if r["pnl"] > 0 else 0
    series = [days[d] for d in sorted(days)]
    cum = peak = 0; mdd = 0
    for x in series:
        cum += x; peak = max(peak, cum); mdd = min(mdd, cum - peak)
    top2 = sorted(per.values(), reverse=True)[:2]
    return {"total": round(sum(series), 2), "n": n, "win": w,
            "days": days, "worst_day": min(series) if series else 0,
            "best_day": max(series) if series else 0, "mdd": round(mdd, 2),
            "ex_top2": round(sum(series) - sum(top2), 2), "per": per}

base = dict(min_bars=30, or_min=30, orb_buf=0.003, stop_pct=0.012,
            no_new_after="14:40", force_hm="14:50", exit_back_in=True)
variants = {
    "A 现配置": {},
    "B 区间宽≥0.4%": {"or_width_min": 0.004},
    "C 突破放量1.5x": {"vol_filter": True, "vol_mult": 1.5},
    "D B+C": {"or_width_min": 0.004, "vol_filter": True, "vol_mult": 1.5},
    "E 不回区间(只止损/收盘)": {"exit_back_in": False},
    "F 止损1.5%": {"stop_pct": 0.015},
    "G 区间宽≥0.6%": {"or_width_min": 0.006},
    "H B+止损1.5%": {"or_width_min": 0.004, "stop_pct": 0.015},
}
for tag, data, mb, om in [("1m·5日", d1, 30, 30), ("5m·22日", d5, 6, 6)]:
    print("=" * 30, tag)
    for name, over in variants.items():
        cfg = {**base, "min_bars": mb, "or_min": om, **over}
        r = run(data, cfg)
        print("%-24s total %8.2f  n %3d  win %3d  mdd %8.2f  最差日 %8.2f  最好日 %8.2f  去top2 %8.2f"
              % (name, r["total"], r["n"], r["win"], r["mdd"], r["worst_day"], r["best_day"], r["ex_top2"]))
    cfg = {**base, "min_bars": mb, "or_min": om}
    r = run(data, cfg)
    print("按日:", json.dumps(r["days"], ensure_ascii=False))
    print("按股:", json.dumps(r["per"], ensure_ascii=False))
