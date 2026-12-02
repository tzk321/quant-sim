#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用多策略模拟盘引擎（一套代码跑多只 BOT）。
python3 botx.py --profile <name> [--status|--init|--force [--dry]]
每个 profile：profiles/<name>.json；账本 x-<name>-state.json；锁 x-<name>.lock
"""
import json, os, sys, time as _time, fcntl, math, re
from datetime import datetime, timezone, timedelta

CN = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
PROF_DIR = os.path.join(BASE, "profiles")
QCACHE = os.path.join(BASE, ".qcache.json")
sys.path.insert(0, BASE)
import app

COMM_RATE, COMM_MIN, STAMP_RATE, TRANSFER_RATE = 0.00025, 5.0, 0.0005, 0.00001
KL_TTL = 110.0


def now():
    return datetime.now(CN)


def ymd(d=None):
    return (d or now()).strftime("%Y%m%d")


def ymd_dash(d=None):
    return (d or now()).strftime("%Y-%m-%d")


def calc_fee(side, amt):
    comm = max(COMM_MIN, amt * COMM_RATE)
    tr = amt * TRANSFER_RATE
    st = amt * STAMP_RATE if side == "sell" else 0.0
    return round(comm + tr + st, 2)


# ---------- 行情缓存（多 BOT 共用，减请求） ----------
_C = None


def cache():
    global _C
    if _C is None:
        try:
            with open(QCACHE, encoding="utf-8") as f:
                _C = json.load(f)
        except Exception:
            _C = {}
    return _C


def cache_save():
    if _C is None:
        return
    tmp = QCACHE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_C, f)
        os.replace(tmp, QCACHE)
    except Exception:
        pass


def kl(code):
    c = cache()
    e = (c.get("k") or {}).get(code)
    if e and _time.time() - e.get("t", 0) < KL_TTL and e.get("v"):
        return e["v"]
    ks = []
    try:
        r = app.kline(code, klt=101, fqt=1, limit=400)
        ks = r.get("klines") or []
    except Exception:
        ks = []
    if ks:
        c.setdefault("k", {})[code] = {"t": _time.time(), "v": ks}
    return ks or ((e or {}).get("v") or [])


# ---------- 指标 ----------
def _ema(xs, n):
    k = 2.0 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(x * k + out[-1] * (1 - k))
    return out


def _rsi(cl, n=14):
    if len(cl) <= n:
        return None
    g = l = 0.0
    for i in range(1, n + 1):
        d = cl[i] - cl[i - 1]
        g += max(d, 0.0); l += max(-d, 0.0)
    ag, al = g / n, l / n
    for i in range(n + 1, len(cl)):
        d = cl[i] - cl[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
    if al == 0:
        return 100.0
    return 100.0 - 100.0 / (1 + ag / al)


def metrics(ks):
    if not ks or len(ks) < 30:
        return None
    cl = [float(x["close"]) for x in ks]
    hi = [float(x["high"]) for x in ks]
    lo = [float(x["low"]) for x in ks]
    vo = [float(x.get("vol") or 0) for x in ks]
    n = len(cl); last = cl[-1]
    ma = lambda m: (sum(cl[-m:]) / m) if n >= m else None
    ma5, ma10, ma20, ma60 = ma(5), ma(10), ma(20), ma(60)
    mom20 = (last - cl[-21]) / cl[-21] * 100 if n >= 21 and cl[-21] else None
    mom5 = (last - cl[-6]) / cl[-6] * 100 if n >= 6 and cl[-6] else None
    rsi = _rsi(cl, 14)
    difs = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
    deas = _ema(difs, 9)
    hist = [a - b for a, b in zip(difs, deas)]
    vol5 = sum(vo[-5:]) / 5.0
    vol20 = sum(vo[-20:]) / 20.0 if n >= 20 else vol5
    vr = (vol5 / vol20) if vol20 else None
    trs = []
    for i in range(max(1, n - 14), n):
        trs.append(max(hi[i] - lo[i], abs(hi[i] - cl[i - 1]), abs(lo[i] - cl[i - 1])))
    atr = sum(trs) / len(trs) if trs else 0.0
    hi20 = max(hi[-21:-1]) if n >= 22 else max(hi[:-1])
    lo20 = min(lo[-21:-1]) if n >= 22 else min(lo[:-1])
    rets = [(cl[i] - cl[i - 1]) / cl[i - 1] for i in range(max(1, n - 20), n) if cl[i - 1]]
    mu = sum(rets) / len(rets) if rets else 0.0
    var = sum((r - mu) ** 2 for r in rets) / len(rets) if rets else 0.0
    vola = math.sqrt(var) * math.sqrt(252) * 100 if rets else 0.0
    dd = (hi20 - last) / hi20 * 100 if hi20 else 0.0
    s = 50.0
    if ma20:
        s += 10 if last > ma20 else -8
    if ma5 and ma10 and ma20:
        if ma5 > ma10 > ma20: s += 12
        elif ma5 < ma10 < ma20: s -= 10
    if ma60 and last > ma60: s += 5
    if mom20 is not None:
        s += 8 if mom20 > 5 else (-8 if mom20 < -5 else 0)
    s += 8 if difs[-1] > deas[-1] else -6
    if len(hist) > 1 and hist[-1] > hist[-2] and hist[-1] > 0: s += 4
    if rsi is not None:
        s += (-6 if rsi >= 70 else (4 if rsi <= 30 else (rsi - 50) * 0.2))
    if vr:
        s += 6 if vr > 1.3 else (-4 if vr < 0.7 else 0)
    if vola > 70: s -= 5
    if dd > 12: s -= 5
    return {"last": last, "prev": cl[-2] if n >= 2 else last, "ma5": ma5, "ma10": ma10,
            "ma20": ma20, "ma60": ma60, "mom5": mom5, "mom20": mom20, "rsi": rsi,
            "dif": difs[-1], "dea": deas[-1], "atr": atr, "vr": vr, "vola": vola,
            "hi20": hi20, "lo20": lo20, "dd": dd, "score": max(5.0, min(95.0, s)),
            "n": n}


# ---------- 账户 ----------
def prof_file(name):
    if not re.fullmatch(r"[a-z0-9_]{2,12}", str(name)):
        raise SystemExit("bad profile name")
    return os.path.join(PROF_DIR, name + ".json")


def load_prof(name):
    with open(prof_file(name), encoding="utf-8") as f:
        p = json.load(f)
    p["name"] = name
    return p


def paths(p):
    n = p["name"]
    return os.path.join(BASE, "x-%s-state.json" % n), os.path.join(BASE, "x-%s.lock" % n)


def load_state(p):
    sp, _ = paths(p)
    if os.path.exists(sp):
        with open(sp, encoding="utf-8") as f:
            return json.load(f)
    init = float(p.get("init", 10000))
    return {"init": init, "cash": init, "pos": {}, "realized": 0.0, "fees": 0.0,
            "trades": [], "equity": [], "last": {},
            "created": now().strftime("%Y-%m-%d %H:%M:%S")}


def save_state(p, st):
    sp, _ = paths(p)
    tmp = sp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, sp)


def refresh_frozen(st, today):
    for h in st["pos"].values():
        fd = h.get("frozenDate") or today
        if today > fd:
            h["frozen"] = 0; h["frozenDate"] = today
        h["frozen"] = min(h.get("frozen", 0), h.get("sh", 0))


def limit_pct(c):
    c = str(c)
    if c[:3] in ("300", "301", "688", "689"): return 0.20
    if c[0] in ("4", "8"): return 0.30
    return 0.10


def exec_px(q, side):
    if side == "buy":
        dep = (q.get("asks") or [{}])[0].get("p")
    else:
        dep = (q.get("bids") or [{}])[0].get("p")
    return dep or q.get("price")


def equity(st, prices):
    v = st["cash"]
    for c, h in st["pos"].items():
        v += h["sh"] * (prices.get(c) or h["cost"])
    return v


def do_buy(st, code, name, price, qty, today, tag):
    amt = price * qty; fee = calc_fee("buy", amt); pay = amt + fee
    if qty < 100 or pay > st["cash"] + 1e-6:
        return None
    h = st["pos"].get(code) or {"sh": 0, "cost": 0.0, "name": name, "frozen": 0, "frozenDate": today}
    h["cost"] = (h["cost"] * h["sh"] + amt) / (h["sh"] + qty)
    h["sh"] += qty; h["frozen"] = h.get("frozen", 0) + qty; h["name"] = name
    h["frozenDate"] = h.get("frozenDate") or today
    st["pos"][code] = h
    st["cash"] = round(st["cash"] - pay, 2); st["fees"] = round(st["fees"] + fee, 2)
    tr = {"t": now().strftime("%Y-%m-%d %H:%M:%S"), "side": "buy", "code": code, "name": name,
          "price": round(price, 3), "qty": qty, "amt": round(amt, 2), "fee": fee, "reason": tag}
    st["trades"].insert(0, tr); st["trades"] = st["trades"][:300]
    return tr


def do_sell(st, code, price, qty, today, tag):
    h = st["pos"].get(code)
    if not h:
        return None
    able = h["sh"] - h.get("frozen", 0)
    qty = min(int(qty), able)
    if qty <= 0:
        return None
    amt = price * qty; fee = calc_fee("sell", amt); got = amt - fee
    st["realized"] = round(st["realized"] + (price - h["cost"]) * qty, 2)
    st["cash"] = round(st["cash"] + got, 2); st["fees"] = round(st["fees"] + fee, 2)
    h["sh"] -= qty; h["frozen"] = min(h.get("frozen", 0), h["sh"])
    nm = h.get("name") or code
    if h["sh"] <= 0:
        st["pos"].pop(code, None)
    tr = {"t": now().strftime("%Y-%m-%d %H:%M:%S"), "side": "sell", "code": code, "name": nm,
          "price": round(price, 3), "qty": qty, "amt": round(amt, 2), "fee": fee, "reason": tag}
    st["trades"].insert(0, tr); st["trades"] = st["trades"][:300]
    return tr


# ---------- 策略 ----------
def sell_reason(algo, p, h, m, price):
    cost = h["cost"]
    if price >= cost * (1 + p.get("tp", 0.1)):
        return "止盈+%d%%" % round(p.get("tp", 0.1) * 100)
    if price <= cost * (1 - p.get("sl", 0.06)):
        return "止损-%d%%" % round(p.get("sl", 0.06) * 100)
    if algo == "cppi":
        if m and m["score"] < p.get("exit_score", 45):
            return "评分%.0f转弱" % m["score"]
    elif algo == "mom":
        if m is None:
            return None
        if m["mom20"] is not None and m["mom20"] < p.get("exit_mom", 0):
            return "动量转负%.1f" % m["mom20"]
        if m["ma20"] and m["last"] < m["ma20"]:
            return "跌破20日线"
    elif algo == "rev":
        if m is None:
            return None
        if m["ma5"] and m["last"] >= m["ma5"] * (1 + p.get("rev_exit", 0.02)):
            return "回归MA5"
        if m["rsi"] is not None and m["rsi"] > p.get("rsi_exit", 62):
            return "RSI%.0f" % m["rsi"]
    elif algo == "brk":
        if m is None:
            return None
        trail = h.get("hi") or cost
        if price < trail - p.get("atr_mult", 2.0) * (m["atr"] or 0):
            return "ATR跟踪止损"
        if m["ma10"] and m["last"] < m["ma10"]:
            return "跌破10日线"
    elif algo == "ai":
        if m and p.get("regime") in ("neutral", "off") and m["score"] < p.get("exit_score", 45):
            return "评分%.0f转弱" % m["score"]
    return None


def buy_ok(algo, p, m):
    if not m:
        return False, 0, ""
    if algo == "ai":
        reg = p.get("regime", "neutral")
        if reg == "on":
            if m["mom20"] is None or m["mom20"] < p.get("mom_min", 5):
                return False, 0, ""
            if m["ma20"] and m["last"] < m["ma20"]:
                return False, 0, ""
            if m["ma60"] and m["last"] < m["ma60"]:
                return False, 0, ""
            return True, m["mom20"], "进攻 动量%.1f%%" % m["mom20"]
        if reg == "off":
            if m["score"] < p.get("score_off_min", 80):
                return False, 0, ""
            if m["ma20"] and m["last"] < m["ma20"]:
                return False, 0, ""
            return True, m["score"], "防守 评分%.0f" % m["score"]
        if m["score"] < p.get("score_min", 65):
            return False, 0, ""
        if m["ma20"] and m["last"] < m["ma20"] * 0.97:
            return False, 0, ""
        return True, m["score"], "中性 评分%.0f" % m["score"]
    if algo == "cppi":
        if m["score"] < p.get("enter_score", 60):
            return False, 0, ""
        if m["ma20"] and m["last"] < m["ma20"] * 0.97:
            return False, 0, ""
        return True, m["score"], "评分%.0f" % m["score"]
    if algo == "mom":
        if m["mom20"] is None or m["mom20"] < p.get("min_mom", 5):
            return False, 0, ""
        if m["ma20"] and m["last"] < m["ma20"]:
            return False, 0, ""
        if m["ma60"] and m["last"] < m["ma60"]:
            return False, 0, ""
        return True, m["mom20"], "动量%.1f%%" % m["mom20"]
    if algo == "rev":
        if m["rsi"] is None or m["rsi"] > p.get("rsi_buy", 30):
            return False, 0, ""
        if m["ma60"] and m["last"] < m["ma60"] * 0.98:
            return False, 0, ""
        if m["dd"] < p.get("min_dd", 6):
            return False, 0, ""
        return True, -m["rsi"], "超跌RSI%.0f" % m["rsi"]
    if algo == "brk":
        if m["hi20"] and m["last"] < m["hi20"] * (1 + p.get("brk_buf", 0.001)):
            return False, 0, ""
        if m["vr"] is not None and m["vr"] < p.get("vol_mult", 1.2):
            return False, 0, ""
        if m["ma20"] and m["last"] < m["ma20"]:
            return False, 0, ""
        return True, (m["vr"] or 0), "破20日高 量比%.2f" % (m["vr"] or 0)
    return False, 0, ""


def exposure_goal(algo, p, total, st):
    cap = 1.0
    if algo == "ai":
        reg = p.get("regime", "neutral")
        return p.get({"on": "exp_on", "off": "exp_off"}.get(reg, "exp_mid"), 0.45)
    if algo == "cppi":
        floor = p.get("floor", 9000.0)
        mult = p.get("m", 3.0)
        cap = p.get("cap", 0.9)
        cushion = max(0.0, total - floor)
        return min(cap, mult * cushion / total) if total > 0 else 0.0
    return cap


def tick(p, force=False, dry=False):
    algo = p.get("algo", "cppi"); name = p["name"]
    st = load_state(p); today = ymd_dash(); hm = now().strftime("%H:%M")
    if not force:
        if now().weekday() >= 5:
            return {"ok": True, "bot": name, "skip": "weekend"}
        if not ("09:30" <= hm <= "11:35" or "13:00" <= hm <= "15:05"):
            return {"ok": True, "bot": name, "skip": "offhours " + hm}
    univ = p["universe"]
    quotes = {}
    try:
        for q in app.quotes_batch(univ):
            quotes[q.get("code")] = q
    except Exception:
        pass
    live = any(str((q or {}).get("time", ""))[:8] == ymd() for q in quotes.values())
    if not live and not force:
        return {"ok": True, "bot": name, "skip": "not live"}
    refresh_frozen(st, today)
    mts = {}
    for c in univ:
        try:
            mts[c] = metrics(kl(c))
        except Exception:
            pass
    prices = {}
    for c in univ:
        prices[c] = (quotes.get(c) or {}).get("price") or (mts.get(c) or {}).get("last")
    reg = None
    if algo == "ai":
        vals = [m for m in mts.values() if m and m.get("ma20")]
        b = (sum(1 for m in vals if m["last"] > m["ma20"]) / len(vals)) if vals else 0.0
        prev = st.get("regime") or "neutral"
        if b >= p.get("breadth_on", 0.55):
            reg = "on"
        elif b <= p.get("breadth_off", 0.35):
            reg = "off"
        else:
            reg = prev if prev in ("on", "neutral", "off") else "neutral"
        st["regime"] = reg; st["breadth"] = round(b, 3)
        p = dict(p); p["regime"] = reg
        if reg == "on":
            p["max_pos"] = p.get("max_pos_on", 3); p["pos_pct"] = p.get("pos_pct_on", 0.3)
        elif reg == "off":
            p["max_pos"] = p.get("max_pos_off", 1); p["pos_pct"] = p.get("pos_pct_off", 0.15)
        else:
            p["max_pos"] = p.get("max_pos_mid", 3); p["pos_pct"] = p.get("pos_pct_mid", 0.18)
    acted = []; notes = []

    def pnow():
        return {c: prices.get(c) for c in st["pos"]}

    for c in list(st["pos"].keys()):
        h = st["pos"][c]; m = mts.get(c); q = quotes.get(c) or {}
        price = q.get("price") or prices.get(c)
        if not price:
            continue
        if algo == "brk":
            h["hi"] = max(float(h.get("hi") or 0), price)
        reason = "防守清仓" if (algo == "ai" and reg == "off") else sell_reason(algo, p, h, m, price)
        if reason:
            able = h["sh"] - h.get("frozen", 0)
            if able <= 0:
                notes.append(c + " T+1冻结"); continue
            tr = do_sell(st, c, exec_px(q, "sell") if q else price, able, today, reason)
            if tr: acted.append(tr)

    total = equity(st, pnow())
    goal = exposure_goal(algo, p, total, st)
    if algo == "cppi" and st["pos"]:
        for _ in range(8):
            total = equity(st, pnow())
            mkt = total - st["cash"]
            if total <= 0 or mkt <= total * goal * 1.10:
                break
            weak = sorted(st["pos"].items(),
                          key=lambda kv: (mts.get(kv[0]) or {}).get("score", 50))[0]
            c, h = weak; q = quotes.get(c) or {}
            price = q.get("price") or prices.get(c)
            able = h["sh"] - h.get("frozen", 0)
            if not price or able <= 0:
                break
            tr = do_sell(st, c, exec_px(q, "sell") if q else price, able, today, "CPPI降仓")
            if tr: acted.append(tr)

    if algo == "mom" and hm >= p.get("rebal", "09:35") and st.get("rebal") != today:
        ranked = sorted([c for c in univ if mts.get(c) and mts[c]["mom20"] is not None],
                        key=lambda c: -mts[c]["mom20"])
        keep = set(ranked[:p.get("max_pos", 3) + 1])
        for c in list(st["pos"].keys()):
            if c in keep:
                continue
            h = st["pos"][c]; q = quotes.get(c) or {}
            price = q.get("price") or prices.get(c)
            able = h["sh"] - h.get("frozen", 0)
            if not price or able <= 0:
                continue
            tr = do_sell(st, c, exec_px(q, "sell") if q else price, able, today, "轮动调出")
            if tr: acted.append(tr)
        st["rebal"] = today

    cand = []
    held = set(st["pos"].keys())
    for c in univ:
        if c in held:
            continue
        m = mts.get(c); q = quotes.get(c) or {}
        price = q.get("price") or (m or {}).get("last")
        ok, rank, why = buy_ok(algo, p, m)
        if not ok or not price:
            continue
        pct = q.get("pct")
        if pct is not None and pct >= limit_pct(c) * 100 - 0.5:
            continue
        cand.append((rank, c, price, m, why))
    cand.sort(key=lambda x: -x[0])
    for rank, c, price, m, why in cand:
        if len(st["pos"]) >= p.get("max_pos", 3):
            break
        total = equity(st, pnow())
        goal = exposure_goal(algo, p, total, st)
        room = total * goal - (total - st["cash"])
        if room <= 0:
            break
        budget = min(total * p.get("pos_pct", 0.2), room)
        qty = int(budget / (price * 100)) * 100
        if qty < 100:
            if price * 100 <= min(room, total * p.get("one_lot_max_pct", 0.25)) and price * 100 + calc_fee("buy", price * 100) <= st["cash"]:
                qty = 100
            else:
                continue
        while qty >= 100 and price * qty + calc_fee("buy", price * qty) > st["cash"]:
            qty -= 100
        if qty < 100:
            continue
        q = quotes.get(c) or {}
        tr = do_buy(st, c, q.get("name") or c, exec_px(q, "buy") if q else price, qty, today,
                    "%s %s" % (p.get("title", name), why))
        if tr: acted.append(tr)

    total = equity(st, pnow())
    snap = {"d": today, "v": round(total, 2), "cash": round(st["cash"], 2),
            "mkt": round(total - st["cash"], 2)}
    if st["equity"] and st["equity"][-1]["d"] == today:
        st["equity"][-1] = snap
    else:
        st["equity"].append(snap)
    st["last"] = {"t": now().strftime("%Y-%m-%d %H:%M:%S"), "total": round(total, 2),
                  "acted": len(acted)}
    if not dry:
        save_state(p, st)
    cache_save()
    return {"ok": True, "bot": name, "title": p.get("title"), "algo": algo,
            "regime": reg, "breadth": st.get("breadth"),
            "total": round(total, 2), "cash": round(st["cash"], 2),
            "pos": len(st["pos"]), "exposure": round((total - st["cash"]) / total * 100, 1) if total else 0,
            "goal": round(goal * 100, 1), "acted": acted, "notes": notes}


def summary(profile):
    p = load_prof(profile); st = load_state(p)
    qs = {}
    try:
        for q in app.quotes_batch([c for c in st["pos"]] or p["universe"][:1]):
            qs[q.get("code")] = q
    except Exception:
        pass
    prices = {}; pos = []
    for c, h in st["pos"].items():
        q = qs.get(c) or {}
        px = q.get("price") or h["cost"]
        prices[c] = px
        pos.append({"code": c, "name": q.get("name") or h.get("name") or c, "sh": h["sh"],
                    "cost": round(h["cost"], 3), "price": px,
                    "pnl": round((px - h["cost"]) * h["sh"], 2),
                    "pct": round((px / h["cost"] - 1) * 100, 2) if h["cost"] else None,
                    "frozen": h.get("frozen", 0)})
    total = equity(st, prices); init = st["init"]
    hist = st.get("equity") or []; today = ymd_dash(); prev = init
    for e in hist:
        if e["d"] < today:
            prev = e["v"]
    goal = exposure_goal(p.get("algo", "cppi"), p, total, st)
    return {"ok": True, "bot": p["name"], "title": p.get("title", p["name"]), "algo": p.get("algo"),
            "regime": st.get("regime"), "breadth": st.get("breadth"),
            "init": init, "cash": round(st["cash"], 2), "mkt": round(total - st["cash"], 2),
            "total": round(total, 2), "pnl": round(total - init, 2),
            "ret": round((total / init - 1) * 100, 2),
            "daypnl": round(total - prev, 2),
            "dayret": round((total - prev) / prev * 100, 2) if prev else 0,
            "goal": round(goal * 100, 1),
            "pos": pos, "trades": (st.get("trades") or [])[:30], "equity": hist,
            "last": st.get("last"), "universe": p.get("universe"), "max_pos": p.get("max_pos"),
            "fees": round(st.get("fees", 0), 2), "realized": round(st.get("realized", 0), 2)}


def main():
    a = sys.argv[1:]
    if "--profile" not in a:
        print(json.dumps({"ok": False, "err": "用 --profile <name>"}, ensure_ascii=False)); return
    name = a[a.index("--profile") + 1]
    p = load_prof(name)
    need_lock = not any(x in a for x in ("--init", "--status"))
    lk = None
    if need_lock:
        _, lp = paths(p)
        lk = open(lp, "w")
        fcntl.flock(lk, fcntl.LOCK_EX)
    try:
        if "--init" in a:
            sp, _ = paths(p)
            if os.path.exists(sp) and "--force" not in a:
                print("state exists:", sp)
            else:
                st = load_state(p); save_state(p, st)
                print(json.dumps(st, ensure_ascii=False))
        elif "--status" in a:
            print(json.dumps(summary(name), ensure_ascii=False, indent=1))
        else:
            print(json.dumps(tick(p, force="--force" in a, dry="--dry" in a), ensure_ascii=False))
    finally:
        if lk:
            lk.close()


if __name__ == "__main__":
    main()
