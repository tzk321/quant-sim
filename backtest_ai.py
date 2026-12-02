#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 策略回测器（日线，含费、T+1 语义仅按日线近似）。
python3 backtest_ai.py --profile ai [--days 250] [--file 候选.json] [--json]
用同一套 botx.metrics / 费用口径，信号按当日收盘算，次日开盘成交。
"""
import json, os, sys, argparse
import botx as B

BASE = os.path.dirname(os.path.abspath(__file__))


def load_any(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def run(p, days=250):
    univ = p["universe"]
    data = {}
    dates = set()
    for c in univ:
        ks = B.kl(c)
        if not ks or len(ks) < 80:
            continue
        data[c] = {str(b.get("date", ""))[:10]: b for b in ks}
        dates |= set(data[c].keys())
    dates = sorted(dates)
    if len(dates) > days + 2:
        dates = dates[-days:]
    cash = float(p.get("init", 10000))
    pos = {}          # code -> {"sh":n,"cost":px,"high":px}
    fees = 0.0
    trades = []
    equity = []
    reg = "neutral"
    start = 60

    def m_of(c, d):
        bars = [b for k, b in data[c].items() if k <= d]
        if len(bars) < 30:
            return None
        return B.metrics(bars)

    for i in range(start, len(dates)):
        d = dates[i]
        nxt = dates[i + 1] if i + 1 < len(dates) else None
        mts = {}
        for c in data:
            m = m_of(c, d)
            if m:
                mts[c] = m
        if not mts:
            continue
        # regime
        vals = [m for m in mts.values() if m.get("ma20")]
        breadth = (sum(1 for m in vals if m["last"] > m["ma20"]) / len(vals)) if vals else 0
        if breadth >= p.get("breadth_on", 0.55):
            reg = "on"
        elif breadth <= p.get("breadth_off", 0.35):
            reg = "off"
        # params by regime
        pp = dict(p)
        pp["regime"] = reg
        if reg == "on":
            pp["max_pos"] = p.get("max_pos_on", 3); pp["pos_pct"] = p.get("pos_pct_on", 0.3)
        elif reg == "off":
            pp["max_pos"] = p.get("max_pos_off", 1); pp["pos_pct"] = p.get("pos_pct_off", 0.15)
        else:
            pp["max_pos"] = p.get("max_pos_mid", 3); pp["pos_pct"] = p.get("pos_pct_mid", 0.18)
        goal = {"on": p.get("exp_on", 0.9), "mid": p.get("exp_mid", 0.45),
                "off": p.get("exp_off", 0.15)}.get(reg, 0.45)
        last = {c: mts[c]["last"] for c in mts}
        total = cash + sum(h["sh"] * last.get(c, h["cost"]) for c, h in pos.items())

        # 用次日开盘价成交
        def px(c, key="open"):
            b = (data.get(c) or {}).get(nxt)
            return float(b[key]) if b and b.get(key) else last.get(c)

        if nxt is None:
            break
        # sells
        for c in list(pos.keys()):
            h = pos[c]; m = mts.get(c)
            price = last.get(c, h["cost"])
            reason = None
            if price >= h["cost"] * (1 + p.get("tp", 0.12)):
                reason = "止盈"
            elif price <= h["cost"] * (1 - p.get("sl", 0.07)):
                reason = "止损"
            elif reg == "off":
                reason = "防守清仓"
            elif m and reg != "on" and m["score"] < p.get("exit_score", 45):
                reason = "评分转弱"
            if not reason:
                continue
            op = px(c)
            amt = op * h["sh"]; fee = B.calc_fee("sell", amt)
            cash += amt - fee; fees += fee
            trades.append({"d": nxt, "side": "sell", "c": c, "px": round(op, 3),
                           "sh": h["sh"], "fee": fee, "why": reason,
                           "pnl": round((op - h["cost"]) * h["sh"] - fee, 2)})
            pos.pop(c)
        # buys
        total = cash + sum(h["sh"] * last.get(c, h["cost"]) for c, h in pos.items())
        cand = []
        for c in mts:
            if c in pos:
                continue
            ok, rank, why = B.buy_ok("ai", pp, mts[c])
            if ok:
                cand.append((rank, c, why))
        cand.sort(key=lambda x: -x[0])
        for rank, c, why in cand:
            if len(pos) >= pp["max_pos"]:
                break
            total = cash + sum(h["sh"] * last.get(cc, h["cost"]) for cc, h in pos.items())
            room = total * goal - (total - cash)
            if room <= 0:
                break
            budget = min(total * pp["pos_pct"], room)
            op = px(c)
            qty = int(budget / (op * 100)) * 100
            if qty < 100:
                if op * 100 <= min(room, total * p.get("one_lot_max_pct", 0.32)) and op * 100 + B.calc_fee("buy", op * 100) <= cash:
                    qty = 100
                else:
                    continue
            while qty >= 100 and op * qty + B.calc_fee("buy", op * qty) > cash:
                qty -= 100
            if qty < 100:
                continue
            amt = op * qty; fee = B.calc_fee("buy", amt)
            cash -= amt + fee; fees += fee
            pos[c] = {"sh": qty, "cost": op, "high": op}
            trades.append({"d": nxt, "side": "buy", "c": c, "px": round(op, 3),
                           "sh": qty, "fee": fee, "why": why})
        total = cash + sum(h["sh"] * last.get(c, h["cost"]) for c, h in pos.items())
        equity.append({"d": d, "v": round(total, 2)})

    if not equity:
        return {"ok": False, "err": "no data"}
    init = float(p.get("init", 10000))
    vals = [e["v"] for e in equity]
    peak = vals[0]; mdd = 0
    for v in vals:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak * 100)
    ret = (vals[-1] / init - 1) * 100
    wins = [t for t in trades if t["side"] == "sell" and t.get("pnl", 0) > 0]
    sells = [t for t in trades if t["side"] == "sell"]
    return {"ok": True, "profile": p.get("title"), "days": len(equity),
            "start": equity[0]["d"], "end": equity[-1]["d"], "ret": round(ret, 2),
            "mdd": round(mdd, 2), "trades": len(trades), "sells": len(sells),
            "winrate": round(len(wins) / len(sells) * 100, 1) if sells else None,
            "fees": round(fees, 2), "final": vals[-1]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="ai")
    ap.add_argument("--file")
    ap.add_argument("--days", type=int, default=250)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    p = load_any(a.file) if a.file else B.load_prof(a.profile)
    p.setdefault("init", 10000)
    r = run(p, a.days)
    print(json.dumps(r, ensure_ascii=False) if a.json else
          json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
