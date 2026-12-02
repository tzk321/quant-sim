#!/usr/bin/env python3
# 候选短线策略对比（全部同一套约束：每天最多1次T、14:50强平、100股×手数、含费）
#  A vwap_mr   VWAP 均值回归（GitHub vwap_mr）+ 隔夜跳空方向过滤
#  B orb       开盘区间突破（GitHub orb）
#  C rsi       RSI(5) 超买超卖回归
import json, math, statistics
from backtest_t import by_day, rsi, fee
from backtest_t_sweep import get_data, CACHE

def pnl_of(side, px, xp, q):
    if side == "long":
        return round((xp - px) * q - fee("buy", px * q) - fee("sell", xp * q), 2)
    return round((px - xp) * q - fee("sell", px * q) - fee("buy", xp * q), 2)

def sim_day(bars, cfg, qty, prev_close):
    if len(bars) < cfg["min_bars"] + 5:
        return 0.0, None
    strat = cfg["strat"]
    vnum = vden = 0.0; closes = []; rets = []; vwap = bars[0]["c"]
    orh = max(b["h"] for b in bars[:cfg["or_min"]])
    orl = min(b["l"] for b in bars[:cfg["or_min"]])
    up_bias = prev_close is not None and bars[0]["o"] >= prev_close
    pos = None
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
        # 出场
        if pos:
            side, px, q = pos["side"], pos["px"], pos["q"]
            hit = None
            if side == "long":
                if b["l"] <= px * (1 - cfg["stop_pct"]):
                    hit = (px * (1 - cfg["stop_pct"]), "stop")
                elif strat == "orb" and b["c"] < orh:
                    hit = (b["c"], "back_in_or")
                elif strat in ("vwap_mr", "rsi") and (dev >= cfg["exit_dev"] or (strat == "rsi" and rsi(closes, 5) and rsi(closes, 5) >= 50)):
                    hit = (b["c"], "tp")
                elif hm >= cfg["force_hm"]:
                    hit = (b["c"], "eod")
            else:
                if b["h"] >= px * (1 + cfg["stop_pct"]):
                    hit = (px * (1 + cfg["stop_pct"]), "stop")
                elif strat == "orb" and b["c"] > orl:
                    hit = (b["c"], "back_in_or")
                elif strat in ("vwap_mr", "rsi") and (dev <= -cfg["exit_dev"] or (strat == "rsi" and rsi(closes, 5) and rsi(closes, 5) <= 50)):
                    hit = (b["c"], "tp")
                elif hm >= cfg["force_hm"]:
                    hit = (b["c"], "eod")
            if hit:
                xp, why = hit
                return pnl_of(side, px, xp, q), {"side": side, "entry": round(px, 3), "exit": round(xp, 3),
                                                 "qty": q, "why": why, "pnl": pnl_of(side, px, xp, q),
                                                 "hm_in": pos["hm"], "hm_out": hm}
        if pos or i < cfg["min_bars"] or hm >= "14:40":
            continue
        nxt = bars[i + 1] if i + 1 < len(bars) else None
        if not nxt: break
        r = rsi(closes, 5)
        sig = None
        if strat == "vwap_mr":
            if len(rets) < 15: continue
            s = statistics.pstdev(rets[-cfg["sigma_win"]:]) * math.sqrt(30)
            band = min(cfg["band_max"], max(cfg["band_min"], cfg["band_k"] * s))
            if r is None: continue
            can_short = (not cfg.get("gap_bias")) or (not up_bias)
            can_long = (not cfg.get("gap_bias")) or up_bias
            if can_short and dev >= band and r >= cfg["rsi_hi"]: sig = "short"
            elif can_long and dev <= -band and r <= cfg["rsi_lo"]: sig = "long"
        elif strat == "orb":
            buf = cfg["orb_buf"]
            if b["c"] > orh * (1 + buf) and dev > 0: sig = "long"
            elif b["c"] < orl * (1 - buf) and dev < 0: sig = "short"
        elif strat == "rsi":
            if r is None: continue
            if r <= cfg["rsi_lo"] and dev <= 0: sig = "long"
            elif r >= cfg["rsi_hi"] and dev >= 0: sig = "short"
        if sig == "long":
            pos = {"side": "long", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
        elif sig == "short":
            pos = {"side": "short", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
    return 0.0, None

def sim(bars, cfg, qty):
    days = by_day(bars); tot = 0.0; n = 0; wins = 0; rows = []; prev = None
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
    base = dict(min_bars=30, stop_pct=0.012, force_hm="14:50", exit_dev=0.003,
                sigma_win=30, band_k=1.0, band_min=0.008, band_max=0.03, rsi_hi=72, rsi_lo=28,
                or_min=30, orb_buf=0.002, gap_bias=True)
    cfgs = []
    for bk, bmin in [(1.0, .008), (1.5, .012), (2.0, .015)]:
        for stop in [0.008, 0.012, 0.02]:
            for ed in [0.0, 0.003, 0.006]:
                cfgs.append({**base, "strat": "vwap_mr", "band_k": bk, "band_min": bmin,
                             "stop_pct": stop, "exit_dev": ed})
    for om in [15, 30, 45, 60]:
        for buf in [0.001, 0.003]:
            for stop in [0.008, 0.012, 0.02]:
                cfgs.append({**base, "strat": "orb", "or_min": om, "orb_buf": buf, "stop_pct": stop})
    for stop in [0.008, 0.012, 0.02]:
        for lo, hi in [(20, 80), (25, 75), (30, 70), (35, 65)]:
            cfgs.append({**base, "strat": "rsi", "stop_pct": stop, "rsi_lo": lo, "rsi_hi": hi})
    res = []
    for cfg in cfgs:
        tot = 0; n = 0; w = 0
        for c, bars in data.items():
            p, nn, ww, _ = sim(bars, cfg, holds.get(c, 100))
            tot += p; n += nn; w += ww
        keep = {k: cfg[k] for k in ("strat", "stop_pct", "exit_dev", "band_k", "band_min", "or_min", "orb_buf", "rsi_lo", "rsi_hi") if k in cfg}
        res.append({"cfg": keep, "pnl": round(tot, 2), "n": n, "win": w})
    res.sort(key=lambda x: -x["pnl"])
    for r in res[:20]:
        print(r["cfg"], "pnl", r["pnl"], "n", r["n"], "win", r["win"])
    json.dump(res, open("/root/amcp/sim/backtest_t_alts.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
