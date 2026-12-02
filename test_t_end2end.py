#!/usr/bin/env python3
# 端到端验证：用真实历史 1 分钟 K 逐分钟驱动 bot.t_tick()，看 ORB 做T是否按预期开平仓
import json, sys, os
from datetime import datetime, timezone, timedelta
sys.path.insert(0, "/root/amcp/sim")
import bot
from backtest_t import sina_m1, by_day, fee

CN = timezone(timedelta(hours=8))
bot.STATE = "/tmp/test-bot-state.json"

def run_day(code, day, qty, prev_close, name="TEST", verbose=True):
    bars = by_day(sina_m1(code))[day]
    idx = {b["t"][11:16]: i for i, b in enumerate(bars)}
    st = {"init": 10000.0, "cash": 5000.0,
          "pos": {code: {"sh": qty, "cost": round(bars[0]["o"], 3), "name": name,
                         "frozen": 0, "frozenDate": "2026-01-01"}},
          "realized": 0.0, "fees": 0.0, "trades": [], "equity": [], "last": {},
          "created": "x"}
    bot.save_state(st)

    def cur_hm():
        return cur[0]

    cur = [None]
    orig_now = bot.now
    def fake_now():
        d = datetime.strptime(day + " " + cur[0], "%Y-%m-%d %H:%M").replace(tzinfo=CN)
        return d
    bot.now = fake_now

    def fake_quotes(codes):
        i = idx[cur[0]]
        b = bars[i]
        return [{"code": code, "name": name, "price": b["c"], "prev": prev_close,
                 "open": bars[0]["o"], "time": day.replace("-", "") + cur[0].replace(":", "") + "00"}]

    def fake_kline(c, klt=1, limit=400):
        i = idx[cur[0]]
        out = [{"date": x["t"][:16], "open": x["o"], "high": x["h"], "low": x["l"],
                "close": x["c"], "vol": x["v"]} for x in bars[:i]]
        return {"code": c, "name": name, "klines": out}

    bot.app.quotes_batch = fake_quotes
    bot.app.kline = fake_kline
    log = []
    for b in bars:
        hm = b["t"][11:16]
        if hm > "15:00":
            break
        cur[0] = hm
        r = bot.t_tick(force=False, dry=False)
        for tr in (r.get("acted") or []):
            log.append(tr)
    bot.now = orig_now
    s = json.load(open(bot.STATE, encoding="utf-8"))
    ts = (s.get("t") or {}).get(day, {})
    if verbose:
        print("==", code, day, "qty", qty, "prev", prev_close)
        for tr in log:
            print("   ", tr["t"][11:16], tr["side"], tr["qty"], "@", tr["price"], tr["reason"])
        print("   t_pnl", s.get("t_pnl"), "t_count", s.get("t_count"), "pos", s["pos"].get(code), "cash", s["cash"])
    return log, s

if __name__ == "__main__":
    # 11-27 大涨日 / 12-01 下跌日；用各自前一交易日收盘做昨收
    d1 = by_day(sina_m1("002050"))
    run_day("002050", "2026-11-27", 100, d1["2026-11-26"][-1]["c"], "三花智控")
    os.remove(bot.STATE)
    d2 = by_day(sina_m1("002185"))
    run_day("002185", "2026-12-01", 200, d2["2026-11-30"][-1]["c"], "华天科技")
