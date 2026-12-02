#!/usr/bin/env python3
# 激进量化机器人：独立 1 万模拟账户。同内核，但持仓更多、换手更快、带动量/量比加权；
# 由 sim-aggr.timer 每 5 分钟跑一次，sim-aggr-t.timer 每分钟做 T。
import json, os, sys, time as _time, fcntl
from datetime import datetime, timezone, timedelta
CN = timezone(timedelta(hours=8))
BASE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, "aggr-config.json")
STATE = os.path.join(BASE, "aggr-state.json")
sys.path.insert(0, BASE)
import app

COMM_RATE, COMM_MIN, STAMP_RATE, TRANSFER_RATE = 0.00025, 5.0, 0.0005, 0.00001

def now(): return datetime.now(CN)
def ymd(d=None): return (d or now()).strftime("%Y%m%d")
def ymd_dash(d=None): return (d or now()).strftime("%Y-%m-%d")
def calc_fee(side, amt):
    comm = max(COMM_MIN, amt * COMM_RATE)
    tr = amt * TRANSFER_RATE
    st = amt * STAMP_RATE if side == "sell" else 0.0
    return round(comm + tr + st, 2)

def load_cfg():
    with open(CFG, encoding="utf-8") as f:
        return json.load(f)

def load_state(cfg=None):
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    c = cfg or load_cfg()
    return {"init": float(c.get("init", 10000)), "cash": float(c.get("init", 10000)),
            "pos": {}, "realized": 0.0, "fees": 0.0, "trades": [], "equity": [], "last": {},
            "created": now().strftime("%Y-%m-%d %H:%M:%S")}

def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)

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
        p = prices.get(c)
        v += h["sh"] * (p if p else h["cost"])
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
    if not h: return None
    able = h["sh"] - h.get("frozen", 0)
    qty = min(int(qty), able)
    if qty <= 0: return None
    amt = price * qty; fee = calc_fee("sell", amt); got = amt - fee
    st["realized"] = round(st["realized"] + (price - h["cost"]) * qty, 2)
    st["cash"] = round(st["cash"] + got, 2); st["fees"] = round(st["fees"] + fee, 2)
    h["sh"] -= qty; h["frozen"] = min(h.get("frozen", 0), h["sh"])
    if h["sh"] <= 0: st["pos"].pop(code, None)
    tr = {"t": now().strftime("%Y-%m-%d %H:%M:%S"), "side": "sell", "code": code,
          "name": h.get("name") or code, "price": round(price, 3), "qty": qty,
          "amt": round(amt, 2), "fee": fee, "reason": tag}
    st["trades"].insert(0, tr); st["trades"] = st["trades"][:300]
    return tr

def _tday(st, today):
    d = st.setdefault("t", {})
    for k in list(d.keys()):
        if k != today:
            d.pop(k, None)
    return d.setdefault(today, {})

def _tqty(h, side, max_pct, price, cash):
    if side == "sell":
        able = h["sh"] - h.get("frozen", 0)
        if able < 100:
            return 0
        q = int((h["sh"] * max_pct) // 100) * 100
        if q < 100:
            q = 100 if able >= 100 else 0
        return min(q, able)
    if h["sh"] < 100:
        return 0
    q = 100
    if price * q + calc_fee("buy", price * q) > cash:
        return 0
    return q

def _t_bars(code, today, hm=None):
    """当日 1 分钟 K；hm 给了就只留已经走完的分钟（不含正在走的那根）。"""
    try:
        r = app.kline(code, klt=1, limit=400)
    except Exception:
        return []
    out = [b for b in (r.get("klines") or []) if str(b.get("date", ""))[:10] == today]
    if hm:
        out = [b for b in out if str(b.get("date", ""))[11:16] < hm]
    return out


def _t_orb(bars, or_min):
    """开盘区间：当日头 or_min 根 1 分钟 K 的高低点（区间一旦形成就不再变）。"""
    if len(bars) < or_min:
        return None, None, False
    ob = bars[:or_min]
    return max(b["high"] for b in ob), min(b["low"] for b in ob), True


def _t_vwap(bars):
    num = den = 0.0
    for b in bars:
        num += (b["high"] + b["low"] + b["close"]) / 3.0 * b["vol"]
        den += b["vol"]
    return (num / den) if den else None


def t_tick(force=False, dry=False):
    """日内做T：开盘区间突破 ORB（来源：github.com/spagnola-analytics/intraday-strategies orb/）。
    等 09:30–10:00 开盘区间成形，价格带量突破区间上沿且站上 VWAP 才低吸加一腿，
    跌破下沿且位于 VWAP 下才高抛一腿；收盘前 14:50 还原，不改变隔夜仓位。"""
    cfg = load_cfg(); tc = cfg.get("t") or {}
    if not tc.get("enabled", True):
        return {"ok": True, "skip": "t disabled"}
    st = load_state(cfg); today = ymd_dash(); hm = now().strftime("%H:%M")
    if not force:
        if now().weekday() >= 5:
            return {"ok": True, "skip": "weekend"}
        if not ("09:30" <= hm <= "11:30" or "13:00" <= hm <= "15:00"):
            return {"ok": True, "skip": "offhours " + hm}
    if not st["pos"]:
        return {"ok": True, "skip": "no pos"}
    quotes = {}
    stale = []
    for d, m in (st.get("t") or {}).items():
        if d != today:
            for c, ts in (m or {}).items():
                if ts.get("open"):
                    stale.append((c, ts))
    qcodes = list(st["pos"].keys()) + [c for c, _ in stale if c not in st["pos"]]
    try:
        for q in app.quotes_batch(qcodes):
            quotes[q.get("code")] = q
    except Exception:
        pass
    refresh_frozen(st, today)
    tday = _tday(st, today)
    acted = []; notes = []
    force_hm = tc.get("force_hm", "14:50")
    no_new = tc.get("no_new_after", "14:40")
    or_min = int(tc.get("or_min", 30))
    buf = float(tc.get("orb_buf", 0.003))
    stop = float(tc.get("stop_pct", 0.02))
    maxp = float(tc.get("max_qty_pct", 0.5))
    vol_mult = float(tc.get("vol_mult", 2.0) or 0)
    gap_max = float(tc.get("gap_max", 0.02) or 0)
    codes = list(st["pos"].keys())
    for c, ts0 in tday.items():
        if ts0.get("open") and c not in codes:
            codes.append(c)
    # ---- 跨日没还原的 T 腿：先按现价补回来（宁可差几分，不留过夜暴露）----
    for c, ts in stale:
        q = quotes.get(c) or {}
        price = q.get("price")
        if not price:
            notes.append(c + " 昨日T腿未还原且无报价")
            continue
        if ts["dir"] == "long":
            r = do_sell(st, c, price, ts["qty"], today, "T跨日还原")
        else:
            r = do_buy(st, c, q.get("name") or c, price, ts["qty"], today, "T跨日还原")
        if r:
            opx = ts["open"]
            pnl = ((opx - price) if ts["dir"] == "short" else (price - opx)) * ts["qty"] - r["fee"] - ts.get("fee", 0.0)
            st["t_pnl"] = round(st.get("t_pnl", 0) + pnl, 2)
            st["t_count"] = st.get("t_count", 0) + 1
            ts.update({"open": None, "done": True, "close": round(price, 3), "pnl": round(pnl, 2)})
            tday[c] = {"dir": ts["dir"], "qty": ts["qty"], "done": True, "pnl": round(pnl, 2)}
            acted.append(r)
    for code in codes:
        h = st["pos"].get(code) or {"sh": 0, "cost": 0.0, "name": code, "frozen": 0, "frozenDate": today}
        q = quotes.get(code) or {}
        price = q.get("price")
        if not price:
            continue
        ts = tday.get(code)
        # ---- 已有 T 腿：只管平 ----
        if ts and ts.get("open"):
            opx = ts["open"]; d = ts["dir"]
            orh, orl, orok = _t_orb(_t_bars(code, today, hm), or_min)
            reason = None
            if (not force) and hm >= force_hm:
                reason = "T收盘前还原"
            elif d == "long":
                if price <= opx * (1 - stop):
                    reason = "T止损"
                elif orok and price < orh:
                    reason = "T跌破区间"
            else:
                if price >= opx * (1 + stop):
                    reason = "T止损"
                elif orok and price > orl:
                    reason = "T突破区间"
            if reason:
                if d == "long":
                    r = do_sell(st, code, price, ts["qty"], today, reason)
                else:
                    r = do_buy(st, code, q.get("name") or h.get("name") or code, price, ts["qty"], today, reason)
                if r:
                    pnl = ((opx - price) if d == "short" else (price - opx)) * ts["qty"] - r["fee"] - ts.get("fee", 0.0)
                    ts.update({"open": None, "done": True, "close": round(price, 3), "pnl": round(pnl, 2),
                               "reason": reason})
                    st["t_pnl"] = round(st.get("t_pnl", 0) + pnl, 2)
                    st["t_count"] = st.get("t_count", 0) + 1
                    acted.append(r)
            continue
        if ts and ts.get("done"):
            continue
        if (not force) and hm >= no_new:
            continue
        if code not in st["pos"]:
            continue
        bars = _t_bars(code, today, hm)
        orh, orl, orok = _t_orb(bars, or_min)
        vw = _t_vwap(bars)
        if not orok or not vw:
            continue
        dev = price / vw - 1
        able = h["sh"] - h.get("frozen", 0)
        vol_avg = sum(b["vol"] for b in bars[:or_min]) / float(or_min)
        vol_ok = (vol_mult <= 0) or (vol_avg > 0 and bars[-1]["vol"] >= vol_mult * vol_avg)
        opn = q.get("open"); pc = q.get("prev")
        gap_ok = (gap_max <= 0) or (not opn) or (not pc) or (abs(opn / pc - 1) <= gap_max)
        if price > orh * (1 + buf) and dev > 0 and vol_ok and gap_ok:
            # 向上突破：低吸加一腿（收盘前用底仓卖回，保持隔夜仓位）
            if able < 100:
                notes.append(code + " 底仓全冻结，不能T")
                continue
            qty = _tqty(h, "buy", maxp, price, st["cash"])
            qty = min(qty, able)
            if qty >= 100:
                r = do_buy(st, code, q.get("name") or h.get("name") or code, price, qty, today, "T低吸突破")
                if r:
                    tday[code] = {"dir": "long", "qty": qty, "open": round(price, 3),
                                  "ref": round(orh, 3), "orh": round(orh, 3), "orl": round(orl, 3),
                                  "fee": r["fee"], "strat": "orb", "done": False}
                    acted.append(r)
        elif price < orl * (1 - buf) and dev < 0 and vol_ok and gap_ok:
            # 向下跌破：高抛一腿（回落接回）
            qty = _tqty(h, "sell", maxp, price, st["cash"])
            if qty >= 100:
                r = do_sell(st, code, price, qty, today, "T高抛破位")
                if r:
                    tday[code] = {"dir": "short", "qty": qty, "open": round(price, 3),
                                  "ref": round(orl, 3), "orh": round(orh, 3), "orl": round(orl, 3),
                                  "fee": r["fee"], "strat": "orb", "done": False}
                    acted.append(r)
    st["last_t"] = {"t": now().strftime("%Y-%m-%d %H:%M:%S"), "hm": hm, "acted": len(acted)}
    if not dry:
        save_state(st)
    return {"ok": True, "hm": hm, "acted": acted, "notes": notes,
            "t_pnl": st.get("t_pnl", 0), "t_count": st.get("t_count", 0)}


def tick(force=False, dry=False):
    cfg = load_cfg(); st = load_state(cfg); today = ymd_dash(); hm = now().strftime("%H:%M")
    if not force:
        if now().weekday() >= 5:
            return {"ok": True, "skip": "weekend"}
        if not ("09:30" <= hm <= "11:35" or "13:00" <= hm <= "15:05"):
            return {"ok": True, "skip": "offhours " + hm}
    univ = cfg["universe"]
    quotes = {}
    try:
        for q in app.quotes_batch(univ):
            quotes[q.get("code")] = q
    except Exception:
        pass
    live = any(str((q or {}).get("time", ""))[:8] == ymd() for q in quotes.values())
    if not live and not force:
        return {"ok": True, "skip": "not live"}
    refresh_frozen(st, today)
    acted = []; notes = []
    qmap = {}
    app._em_down_until = _time.time() + 3600  # 机器人只走腾讯 K 线，别每次等东财超时
    for c in univ:
        try: qmap[c] = app.quant(c)
        except Exception: pass
    prices = {c: ((quotes.get(c) or {}).get("price") or (qmap.get(c) or {}).get("price")) for c in univ}
    for c in list(st["pos"].keys()):
        ts = (st.get("t") or {}).get(today, {}).get(c)
        if ts and ts.get("open"):
            notes.append(c + " T进行中，跳过主策略"); continue
        h = st["pos"][c]; q = quotes.get(c) or {}
        price = q.get("price") or prices.get(c)
        if not price: continue
        info = qmap.get(c) or {}
        sc = info.get("score"); act = (info.get("strat") or {}).get("action")
        reason = None
        if price >= h["cost"] * (1 + cfg["tp"]): reason = "止盈+%d%%" % int(cfg["tp"] * 100)
        elif price <= h["cost"] * (1 - cfg["sl"]): reason = "止损-%d%%" % int(cfg["sl"] * 100)
        elif sc is not None and sc < cfg["exit_score"]: reason = "评分跌到%.0f" % sc
        elif act == "偏空": reason = "策略转空"
        if reason:
            able = h["sh"] - h.get("frozen", 0)
            if able <= 0:
                notes.append(c + " T+1冻结"); continue
            px = exec_px(q, "sell") if q else price
            tr = do_sell(st, c, px, able, today, reason)
            if tr: acted.append(tr)
    held = set(st["pos"].keys())
    cand = []
    for c in univ:
        if c in held: continue
        ts = (st.get("t") or {}).get(today, {}).get(c)
        if ts and ts.get("open"):
            continue
        info = qmap.get(c) or {}; q = quotes.get(c) or {}
        sc = info.get("score"); stt = info.get("strat") or {}
        price = q.get("price") or info.get("price")
        if sc is None or not price or sc < cfg["enter_score"]: continue
        if stt.get("action") == "偏空": continue
        pct = q.get("pct")
        if pct is not None and pct >= limit_pct(c) * 100 - 0.5: continue
        mom = info.get("mom20") or 0.0
        vr = info.get("vol_ratio") or 1.0
        vola = info.get("volatility") or 0.0
        boost = max(-6.0, min(15.0, mom * 1.2)) + max(0.0, min(5.0, (vr - 1) * 2)) - max(0.0, (vola - 45) * 0.1)
        cand.append((sc + (stt.get("bull") or 0) * 4 + boost, c, price, info))
    cand.sort(reverse=True)
    # 开盘分批：second_after 之前最多先开 first_max 只，之后补齐，避免开盘一次性扫货
    eb = cfg.get("entry_batches") or {}
    if eb:
        first_max = int(eb.get("first_max", 3))
        second_after = eb.get("second_after", "10:00")
        bought_today = 0
        for _t in st.get("trades") or []:
            if str(_t.get("t", ""))[:10] != today:
                continue
            if _t.get("side") == "buy" and str(_t.get("reason", "")).startswith("策略买入"):
                bought_today += 1
        cap_now = cfg["max_pos"] if hm >= second_after else first_max
        if bought_today >= cap_now:
            cand = []
    for rank, c, price, info in cand:
        if len(st["pos"]) >= cfg["max_pos"]: break
        pnow = {cc: ((quotes.get(cc) or {}).get("price") or prices.get(cc)) for cc in st["pos"]}
        total = equity(st, pnow)
        budget = total * cfg["pos_pct"]
        qty = int(budget / (price * 100)) * 100
        if qty < 100:
            if price * 100 <= total * cfg["one_lot_max_pct"] and price * 100 + calc_fee("buy", price * 100) <= st["cash"]:
                qty = 100
            else:
                continue
        while qty >= 100 and price * qty + calc_fee("buy", price * qty) > st["cash"]:
            qty -= 100
        if qty < 100: continue
        q = quotes.get(c) or {}
        px = exec_px(q, "buy") if q else price
        tr = do_buy(st, c, info.get("name") or q.get("name") or c, px, qty, today,
                    "策略买入 %.0f分 %s" % (rank, (info.get("strat") or {}).get("action") or ""))
        if tr: acted.append(tr)
    pnow = {cc: ((quotes.get(cc) or {}).get("price") or prices.get(cc)) for cc in st["pos"]}
    eq = equity(st, pnow)
    snap = {"d": today, "v": round(eq, 2), "cash": round(st["cash"], 2), "mkt": round(eq - st["cash"], 2)}
    if st["equity"] and st["equity"][-1]["d"] == today:
        st["equity"][-1] = snap
    else:
        st["equity"].append(snap)
    st["last"] = {"t": now().strftime("%Y-%m-%d %H:%M:%S"), "total": round(eq, 2), "acted": len(acted)}
    if not dry: save_state(st)
    return {"ok": True, "total": round(eq, 2), "cash": round(st["cash"], 2),
            "pos": len(st["pos"]), "acted": acted, "notes": notes}

def summary():
    cfg = load_cfg(); st = load_state(cfg)
    prices = {}; pos = []
    qs = {}
    try:
        for q in app.quotes_batch(list(st["pos"].keys())):
            qs[q.get("code")] = q
    except Exception:
        pass
    for c, h in st["pos"].items():
        q = qs.get(c) or {}
        p = q.get("price") or h["cost"]
        prices[c] = p
        pnl = (p - h["cost"]) * h["sh"]
        pos.append({"code": c, "name": q.get("name") or h.get("name") or c, "sh": h["sh"],
                    "cost": round(h["cost"], 3), "price": p, "pnl": round(pnl, 2),
                    "pct": round((p / h["cost"] - 1) * 100, 2) if h["cost"] else None,
                    "frozen": h.get("frozen", 0)})
    total = equity(st, prices); init = st["init"]
    hist = st.get("equity") or []
    today = ymd_dash(); prev = init
    for e in hist:
        if e["d"] < today: prev = e["v"]
    return {"ok": True, "init": init, "cash": round(st["cash"], 2),
            "mkt": round(total - st["cash"], 2), "total": round(total, 2),
            "pnl": round(total - init, 2), "ret": round((total / init - 1) * 100, 2),
            "daypnl": round(total - prev, 2), "dayret": round((total - prev) / prev * 100, 2) if prev else 0,
            "pos": pos, "trades": (st.get("trades") or [])[:30], "equity": hist,
            "last": st.get("last"), "universe": cfg.get("universe"), "max_pos": cfg.get("max_pos"),
            "fees": round(st.get("fees", 0), 2), "realized": round(st.get("realized", 0), 2),
            "t_pnl": round(st.get("t_pnl", 0), 2), "t_count": st.get("t_count", 0),
            "t_today": [{"code": c, **v} for c, v in ((st.get("t") or {}).get(today, {})).items()]}

if __name__ == "__main__":
    a = sys.argv[1:]
    need_lock = ("--t" in a) or not any(x in a for x in ("--init", "--status"))
    lk = None
    if need_lock:
        lk = open(os.path.join(BASE, "aggr.lock"), "w")
        fcntl.flock(lk, fcntl.LOCK_EX)
    try:
        if "--init" in a:
            if os.path.exists(STATE) and "--force" not in a:
                print("state exists:", STATE)
            else:
                st = load_state(); save_state(st); print(json.dumps(st, ensure_ascii=False))
        elif "--t" in a:
            print(json.dumps(t_tick(force="--force" in a, dry="--dry" in a), ensure_ascii=False))
        elif "--status" in a:
            print(json.dumps(summary(), ensure_ascii=False, indent=1))
        else:
            print(json.dumps(tick(force="--force" in a, dry="--dry" in a), ensure_ascii=False))
    finally:
        if lk:
            lk.close()
