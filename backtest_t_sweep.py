#!/usr/bin/env python3
# 参数扫 v2：加「隔夜跳空方向过滤」（GitHub vwap_mr 的 require_trend_filter 思路）
# 规则：高开日只做低吸(先买后卖)；低开日只做高抛(先卖后买)。可选 none 对比。
import json, math, os, statistics, sys
from backtest_t import sina_m1, by_day, rsi, fee

CACHE = "/root/amcp/sim/backtest_t_data.json"

def get_data(codes):
    if os.path.exists(CACHE):
        raw = json.load(open(CACHE, encoding="utf-8"))
        if all(c in raw for c in codes):
            return raw
    else:
        raw = {}
    for c in codes:
        if c not in raw:
            b = sina_m1(c)
            if b:
                raw[c] = b
    json.dump(raw, open(CACHE, "w", encoding="utf-8"))
    return raw

def sim_day(bars, cfg, qty, prev_close):
    if len(bars) < cfg["min_bars"] + 5:
        return 0.0, None
    vnum = vden = 0.0; closes = []; rets = []; vwap = bars[0]["c"]
    pos = None
    day_open = bars[0]["o"]
    up_bias = prev_close is not None and day_open >= prev_close
    bias = cfg.get("bias", "none")
    for i, b in enumerate(bars):
        tp = (b["h"] + b["l"] + b["c"]) / 3
        vnum += tp * b["v"]; vden += b["v"]
        vwap = vnum / vden if vden else b["c"]
        closes.append(b["c"])
        if i:
            rets.append(b["c"] / bars[i - 1]["c"] - 1)
            if len(rets) > 60: rets.pop(0)
        hm = b["t"][11:16]
        dev = (b["c"] - vwap) / vwap
        if pos:
            side, px, q = pos["side"], pos["px"], pos["q"]
            hit = None
            if side == "long":
                if b["l"] <= px * (1 - cfg["stop_pct"]): hit = (px * (1 - cfg["stop_pct"]), "stop")
                elif dev >= cfg["exit_dev"] or hm >= cfg["force_hm"]: hit = (b["c"], "tp" if hm < cfg["force_hm"] else "eod")
            else:
                if b["h"] >= px * (1 + cfg["stop_pct"]): hit = (px * (1 + cfg["stop_pct"]), "stop")
                elif dev <= -cfg["exit_dev"] or hm >= cfg["force_hm"]: hit = (b["c"], "tp" if hm < cfg["force_hm"] else "eod")
            if hit:
                xp, why = hit
                if side == "long":
                    pnl = (xp - px) * q - fee("buy", px * q) - fee("sell", xp * q)
                else:
                    pnl = (px - xp) * q - fee("sell", px * q) - fee("buy", xp * q)
                return round(pnl, 2), {"side": side, "entry": round(px, 3), "exit": round(xp, 3),
                                       "qty": q, "why": why, "pnl": round(pnl, 2),
                                       "hm_in": pos["hm"], "hm_out": hm}
        if pos or i < cfg["min_bars"] or hm >= "14:40":
            continue
        if len(rets) < 15:
            continue
        sig = statistics.pstdev(rets[-cfg["sigma_win"]:]) * math.sqrt(30)
        band = min(cfg["band_max"], max(cfg["band_min"], cfg["band_k"] * sig))
        r = rsi(closes, cfg["rsi_n"])
        if r is None: continue
        if cfg.get("trend_cap") and abs(b["c"] / day_open - 1) > cfg["trend_cap"]: continue
        turn_up = i >= 1 and b["c"] > bars[i - 1]["c"]
        turn_dn = i >= 1 and b["c"] < bars[i - 1]["c"]
        nxt = bars[i + 1] if i + 1 < len(bars) else None
        if not nxt: break
        can_short = True; can_long = True
        if bias == "with_gap" and prev_close is not None:
            can_short = not up_bias   # 高开只低吸
            can_long = up_bias
        ok_short = can_short and dev >= band and r >= cfg["rsi_hi"] and (not cfg.get("turn") or turn_dn)
        ok_long = can_long and dev <= -band and r <= cfg["rsi_lo"] and (not cfg.get("turn") or turn_up)
        if ok_short:
            pos = {"side": "short", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
        elif ok_long:
            pos = {"side": "long", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
    return 0.0, None

def sim(bars, cfg, qty):
    days = by_day(bars); tot = 0.0; n = 0; wins = 0; rows = []
    prev = None
    for d in sorted(days):
        p, info = sim_day(days[d], cfg, qty, prev)
        prev = days[d][-1]["c"]
        if info:
            tot += p; n += 1; wins += 1 if p > 0 else 0; info["day"] = d; rows.append(info)
    return round(tot, 2), n, wins, rows

if __name__ == "__main__":
    codes = ["002050", "002261", "601138", "600584", "600460", "002156", "600031", "002185",
             "300433", "002241", "002049", "601689", "600111", "000970", "300224", "000807", "601899"]
    holds = {"002050": 100, "600031": 100, "002185": 200}
    data = get_data(codes)
    print("codes", len(data))
    base = dict(min_bars=30, band_k=1.0, sigma_win=30, band_min=0.008, band_max=0.03,
                exit_dev=0.0, stop_pct=0.012, rsi_n=5, rsi_hi=72, rsi_lo=28,
                force_hm="14:50", turn=False, trend_cap=0)
    grid = []
    for bias in ["none", "with_gap"]:
        for bk, bmin in [(1.0, .008), (1.5, .012), (2.0, .015), (2.5, .018)]:
            for stop in [0.01, 0.015, 0.02, 0.03]:
                for ed in [0.0, 0.003]:
                    for turn in [False, True]:
                        grid.append({**base, "band_k": bk, "band_min": bmin, "stop_pct": stop,
                                     "exit_dev": ed, "turn": turn, "bias": bias})
    res = []
    for cfg in grid:
        tot = 0; n = 0; w = 0; per = {}; allrows = []
        for c, bars in data.items():
            p, nn, ww, rows = sim(bars, cfg, holds.get(c, 100))
            tot += p; n += nn; w += ww; per[c] = round(p, 2); allrows += rows
        res.append({"cfg": {k: cfg[k] for k in ("bias", "band_k", "band_min", "stop_pct", "exit_dev", "turn")},
                    "pnl": round(tot, 2), "n": n, "win": w, "per": per})
    res.sort(key=lambda x: -x["pnl"])
    for r in res[:12]:
        print(r["cfg"], "pnl", r["pnl"], "n", r["n"], "win", r["win"])
    with open("/root/amcp/sim/backtest_t_sweep.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
