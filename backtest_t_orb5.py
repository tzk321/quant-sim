#!/usr/bin/env python3
# ORB 稳健性验证：新浪 5 分钟 K（1023 根 ≈ 21 个交易日）
import json, sys, urllib.parse, urllib.request, time
sys.path.insert(0, "/root/amcp/sim")
from backtest_t_sweep import get_data
from backtest_t_alts import sim_day
from backtest_t import by_day, fee

UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}

def sina_k(code, scale=5, datalen=1023):
    sym = ("sh" if code[0] in "56" else "sz") + code
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?"
           + urllib.parse.urlencode({"symbol": sym, "scale": scale, "ma": "no", "datalen": datalen}))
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
    out = {}
    for c in codes:
        b = sina_k(c, 5, 1023)
        if b: out[c] = b
    print("codes", len(out), "days", len(by_day(next(iter(out.values())))))
    cfg = dict(strat="orb", min_bars=6, stop_pct=0.012, force_hm="14:50", exit_dev=0.003,
               sigma_win=30, band_k=1.0, band_min=0.008, band_max=0.03, rsi_hi=72, rsi_lo=28,
               or_min=6, orb_buf=0.003, gap_bias=True)
    tot = 0; N = 0; W = 0
    for c, bars in out.items():
        p, n, w, rows = sim(bars, cfg, holds.get(c, 100))
        tot += p; N += n; W += w
        print(c, "pnl", p, "n", n, "win", w)
        for r in rows: print("   ", r)
    print("TOTAL 5min ORB", round(tot, 2), "n", N, "win", W)
    json.dump({"total": round(tot, 2), "n": N, "win": W}, open("/root/amcp/sim/backtest_t_orb5.json", "w"))
