#!/usr/bin/env python3
# 做T回测：VWAP 均值回归（GitHub: spagnola-analytics/intraday-strategies vwap_mr）
# 数据：新浪 1 分钟 K（scale=1，datalen=1023 ≈ 5 个交易日）
# 只做 T：有底仓，允许先卖后买 / 先买后卖，每票每天最多 1 次，14:50 强平，不改变隔夜仓位。
import json, math, statistics, urllib.parse, urllib.request, sys, time

UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}
COMM_RATE, COMM_MIN, STAMP_RATE, TRANSFER_RATE = 0.00025, 5.0, 0.0005, 0.00001

def fee(side, amt):
    f = max(COMM_MIN, amt * COMM_RATE) + amt * TRANSFER_RATE
    if side == "sell":
        f += amt * STAMP_RATE
    return round(f, 2)

def sina_m1(code, datalen=1023):
    sym = ("sh" if code[0] in "56" else "sz") + code
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?"
           + urllib.parse.urlencode({"symbol": sym, "scale": 1, "ma": "no", "datalen": datalen}))
    for _ in range(3):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=12).read().decode("utf-8", "ignore")
            arr = json.loads(raw)
            if arr:
                return [{"t": a["day"], "o": float(a["open"]), "h": float(a["high"]),
                         "l": float(a["low"]), "c": float(a["close"]), "v": float(a["volume"])} for a in arr]
        except Exception:
            time.sleep(0.5)
    return []

def by_day(bars):
    d = {}
    for b in bars:
        d.setdefault(b["t"][:10], []).append(b)
    return d

def rsi(closes, n=5):
    if len(closes) <= n:
        return None
    g = l = 0.0
    for i in range(1, n + 1):
        ch = closes[i] - closes[i - 1]
        g += max(ch, 0); l += max(-ch, 0)
    ag, al = g / n, l / n
    for i in range(n + 1, len(closes)):
        ch = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(ch, 0)) / n
        al = (al * (n - 1) + max(-ch, 0)) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)

def simulate_day(bars, cfg, qty):
    """返回 (pnl, info)。bars 当日 1 分钟，含 9:30..15:00。"""
    if len(bars) < cfg["min_bars"] + 5:
        return 0.0, None
    vnum = vden = 0.0
    closes = []
    rets = []
    vwap = bars[0]["c"]
    pos = None
    pnl = 0.0
    info = None
    for i, b in enumerate(bars):
        tp = (b["h"] + b["l"] + b["c"]) / 3
        vnum += tp * b["v"]; vden += b["v"]
        vwap = vnum / vden if vden else b["c"]
        closes.append(b["c"])
        if i:
            rets.append(b["c"] / bars[i - 1]["c"] - 1)
            if len(rets) > 60:
                rets.pop(0)
        hm = b["t"][11:16]
        dev = (b["c"] - vwap) / vwap
        # ---- 持仓管理：先看止损/止盈（用当根高低）----
        if pos:
            side, px, q = pos["side"], pos["px"], pos["q"]
            hit = None
            if side == "long":
                if b["l"] <= px * (1 - cfg["stop_pct"]):
                    hit = (px * (1 - cfg["stop_pct"]), "stop")
                elif dev >= cfg["exit_dev"] or hm >= cfg["force_hm"]:
                    hit = (b["c"], "tp" if hm < cfg["force_hm"] else "eod")
            else:  # short = 先卖后买
                if b["h"] >= px * (1 + cfg["stop_pct"]):
                    hit = (px * (1 + cfg["stop_pct"]), "stop")
                elif dev <= cfg["exit_dev"] or hm >= cfg["force_hm"]:
                    hit = (b["c"], "tp" if hm < cfg["force_hm"] else "eod")
            if hit:
                xp, why = hit
                if side == "long":
                    gross = (xp - px) * q
                    f = fee("buy", px * q) + fee("sell", xp * q)
                else:
                    gross = (px - xp) * q
                    f = fee("sell", px * q) + fee("buy", xp * q)
                pnl = round(gross - f, 2)
                info = {"side": side, "entry": round(px, 3), "exit": round(xp, 3), "qty": q,
                        "why": why, "pnl": pnl, "hm_in": pos["hm"], "hm_out": hm}
                pos = None
                break
        # ---- 开仓：前 min_bars 根不交易 ----
        if pos or i < cfg["min_bars"] or hm >= "14:40":
            continue
        if len(rets) < 15:
            continue
        sig = statistics.pstdev(rets[-cfg["sigma_win"]:]) * math.sqrt(30)
        band = min(cfg["band_max"], max(cfg["band_min"], cfg["band_k"] * sig))
        r = rsi(closes, cfg["rsi_n"])
        if r is None:
            continue
        nxt = bars[i + 1] if i + 1 < len(bars) else None
        if not nxt:
            break
        if dev >= band and r >= cfg["rsi_hi"] and cfg.get("short_first", True):
            pos = {"side": "short", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
        elif dev <= -band and r <= cfg["rsi_lo"]:
            pos = {"side": "long", "px": nxt["o"], "q": qty, "hm": nxt["t"][11:16]}
    return pnl, info

def simulate(bars, cfg, qty):
    days = by_day(bars)
    tot = 0.0; n = 0; wins = 0; rows = []
    for d in sorted(days):
        p, info = simulate_day(days[d], cfg, qty)
        if info:
            tot += p; n += 1; wins += 1 if p > 0 else 0
            info["day"] = d; rows.append(info)
    return round(tot, 2), n, wins, rows

# 旧固定百分比规则（对照）
def simulate_old_day(bars, qty, prev):
    if len(bars) < 20 or not prev:
        return 0.0, None
    pos = None
    for i, b in enumerate(bars):
        hm = b["t"][11:16]
        c = b["c"]
        if pos:
            side, px, q = pos["side"], pos["px"], pos["q"]
            if hm >= "14:50":
                xp = c; why = "eod"
            elif side == "short" and c <= px * 0.992:
                xp = c; why = "buyback"
            elif side == "short" and c >= px * 1.025:
                xp = c; why = "stop"
            elif side == "long" and c >= px * 1.008:
                xp = c; why = "sell"
            elif side == "long" and c <= px * 0.975:
                xp = c; why = "stop"
            else:
                continue
            if side == "long":
                p = (xp - px) * q - fee("buy", px * q) - fee("sell", xp * q)
            else:
                p = (px - xp) * q - fee("sell", px * q) - fee("buy", xp * q)
            return round(p, 2), {"side": side, "entry": round(px, 3), "exit": round(xp, 3),
                                 "qty": q, "why": why, "pnl": round(p, 2), "hm_in": pos["hm"], "hm_out": hm}
        if c >= prev * 1.015:
            pos = {"side": "short", "px": c, "q": qty, "hm": hm}
        elif c <= prev * 0.985:
            pos = {"side": "long", "px": c, "q": qty, "hm": hm}
    return 0.0, None

def simulate_old(bars, qty):
    days = by_day(bars)
    tot = 0.0; n = 0; wins = 0; rows = []
    prev_close = None
    for d in sorted(days):
        daybars = days[d]
        p, info = simulate_old_day(daybars, qty, prev_close)
        prev_close = daybars[-1]["c"]
        if info:
            tot += p; n += 1; wins += 1 if p > 0 else 0
            info["day"] = d; rows.append(info)
    return round(tot, 2), n, wins, rows

BASE_CFG = {
    "min_bars": 30, "band_k": 1.0, "sigma_win": 30, "band_min": 0.008, "band_max": 0.03,
    "exit_dev": 0.0, "stop_pct": 0.012, "rsi_n": 5, "rsi_hi": 72, "rsi_lo": 28,
    "force_hm": "14:50", "short_first": True,
}

if __name__ == "__main__":
    holds = {"002050": 100, "600031": 100, "002185": 200}
    codes = sys.argv[1:] or ["002050", "600031", "002185", "600111", "000807"]
    grand_new = grand_old = 0.0
    detail = {}
    for code in codes:
        bars = sina_m1(code)
        if not bars:
            print(code, "NO DATA"); continue
        d = by_day(bars)
        qty = holds.get(code, 100)
        tn, nn, wn, rn = simulate(bars, BASE_CFG, qty)
        to, no, wo, ro = simulate_old(bars, qty)
        grand_new += tn; grand_old += to
        detail[code] = {"days": sorted(d), "bars": len(bars), "qty": qty,
                        "new": {"pnl": tn, "n": nn, "win": wn, "rows": rn},
                        "old": {"pnl": to, "n": no, "win": wo, "rows": ro}}
        print(code, "days", len(d), sorted(d)[0], "~", sorted(d)[-1], "bars", len(bars), "qty", qty,
              "| NEW", tn, "(", nn, "笔", wn, "胜 ) | OLD", to, "(", no, "笔", wo, "胜 )")
        for r in rn:
            print("   new", r)
        for r in ro:
            print("   old", r)
    print("TOTAL new", round(grand_new, 2), "old", round(grand_old, 2))
    with open("/root/amcp/sim/backtest_t_result.json", "w", encoding="utf-8") as f:
        json.dump({"cfg": BASE_CFG, "detail": detail, "total_new": round(grand_new, 2),
                   "total_old": round(grand_old, 2)}, f, ensure_ascii=False, indent=1)
