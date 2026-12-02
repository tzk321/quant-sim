#!/usr/bin/env python3
# 复核第二轮：放量倍数 / OR 宽度 / 跳空过滤 的稳健性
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

def sim_day(bars, cfg, qty, prev_close):
    if len(bars) < cfg["min_bars"] + 5:
        return None
    orb = bars[:cfg["or_min"]]
    orh = max(b["h"] for b in orb); orl = min(b["l"] for b in orb)
    if (orh - orl) / ((orh + orl) / 2) < cfg.get("or_width_min", 0):
        return None
    if cfg.get("gap_max") and prev_close:
        if abs(bars[0]["o"] / prev_close - 1) > cfg["gap_max"]:
            return None
    vol_avg = statistics.mean(b["v"] for b in orb) or 1
    vnum = vden = 0.0; pos = None
    for i, b in enumerate(bars):
        vnum += (b["h"] + b["l"] + b["c"]) / 3 * b["v"]; vden += b["v"]
        vwap = vnum / vden if vden else b["c"]
        hm = b["t"][11:16]; dev = b["c"] / vwap - 1
        if pos:
            side, px, q = pos["side"], pos["px"], pos["q"]
            hit = None
            if side == "long":
                if b["l"] <= px * (1 - cfg["stop_pct"]): hit = (px * (1 - cfg["stop_pct"]), "stop")
                elif b["c"] < orh: hit = (b["c"], "back_in_or")
                elif hm >= cfg["force_hm"]: hit = (b["c"], "eod")
            else:
                if b["h"] >= px * (1 + cfg["stop_pct"]): hit = (px * (1 + cfg["stop_pct"]), "stop")
                elif b["c"] > orl: hit = (b["c"], "back_in_or")
                elif hm >= cfg["force_hm"]: hit = (b["c"], "eod")
            if hit:
                xp, why = hit
                return {"side": side, "pnl": round(pnl_of(side, px, xp, q), 2), "why": why}
        if pos or i < cfg["min_bars"] or hm >= cfg["no_new_after"]: continue
        if i + 1 >= len(bars): break
        nxt = bars[i + 1]
        vol_ok = True
        if cfg.get("vol_mult"):
            vol_ok = b["v"] >= cfg["vol_mult"] * vol_avg
        buf = cfg["orb_buf"]
        if b["c"] > orh * (1 + buf) and dev > 0 and vol_ok:
            pos = {"side": "long", "px": nxt["o"], "q": qty}
        elif b["c"] < orl * (1 - buf) and dev < 0 and vol_ok:
            pos = {"side": "short", "px": nxt["o"], "q": qty}
    return None

def run(data, cfg):
    days = {}; per = {}; n = w = 0; trade_days = set()
    for c, bars in data.items():
        by = by_day(bars); prev = None
        for d in sorted(by):
            r = sim_day(by[d], cfg, 100, prev); prev = by[d][-1]["c"]
            if r:
                days[d] = round(days.get(d, 0) + r["pnl"], 2)
                per[c] = round(per.get(c, 0) + r["pnl"], 2)
                n += 1; w += 1 if r["pnl"] > 0 else 0; trade_days.add(d)
    series = [days[d] for d in sorted(days)]
    cum = peak = 0; mdd = 0
    for x in series:
        cum += x; peak = max(peak, cum); mdd = min(mdd, cum - peak)
    neg = [x for x in series if x < 0]; pos = [x for x in series if x >= 0]
    top2 = sorted(per.values(), reverse=True)[:2]
    return {"total": round(sum(series), 2), "n": n, "win": w, "mdd": round(mdd, 2),
            "worst": min(series) if series else 0, "best": max(series) if series else 0,
            "neg_sum": round(sum(neg), 2), "pos_sum": round(sum(pos), 2),
            "ex_top2": round(sum(series) - sum(top2), 2), "days": len(days), "per": per}

base = dict(min_bars=30, or_min=30, orb_buf=0.003, stop_pct=0.012,
            no_new_after="14:40", force_hm="14:50")
cfgs = {
    "现配置": {},
    "量1.2x": {"vol_mult": 1.2},
    "量1.5x": {"vol_mult": 1.5},
    "量2.0x": {"vol_mult": 2.0},
    "量3.0x": {"vol_mult": 3.0},
    "量1.5x+跳空2%": {"vol_mult": 1.5, "gap_max": 0.02},
    "量1.5x+宽1%": {"vol_mult": 1.5, "or_width_min": 0.01},
    "量1.5x+止损2%": {"vol_mult": 1.5, "stop_pct": 0.02},
    "量2.0x+止损2%": {"vol_mult": 2.0, "stop_pct": 0.02},
}
if __name__ == "__main__":
    for tag, data, mb, om in [("1m·5日", d1, 30, 30), ("5m·22日", d5, 6, 6)]:
        print("=" * 26, tag)
        for name, over in cfgs.items():
            r = run(data, {**base, "min_bars": mb, "or_min": om, **over})
            print("%-16s total %8.2f n %3d win %3d mdd %8.2f 最差 %7.2f 正和 %8.2f 负和 %9.2f 去top2 %8.2f"
                  % (name, r["total"], r["n"], r["win"], r["mdd"], r["worst"], r["pos_sum"], r["neg_sum"], r["ex_top2"]))
        r = run(data, {**base, "min_bars": mb, "or_min": om, "vol_mult": 1.5})
        print("量1.5x 按日:", json.dumps(r["days"], ensure_ascii=False))
        print("量1.5x 按股:", json.dumps(r["per"], ensure_ascii=False))
