#!/usr/bin/env python3
# 虚拟炒股练习后端：东财K线 + 腾讯实时五档/分时 + 指数 + 资讯 + 托管前端
import json, re, time as _time, html as _html, math, urllib.request, urllib.parse, socket as _socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# DNS 缓存：容器 DNS 偶尔 5s 才回，缓存 60s，避免每个请求都卡一下
_gai = _socket.getaddrinfo
_gai_cache = {}
def _gai_cached(host, port, *args, **kwargs):
    key = (host, port, args, tuple(sorted(kwargs.items())))
    now = _time.time()
    v = _gai_cache.get(key)
    if v and now - v[0] < 60:
        return v[1]
    out = _gai(host, port, *args, **kwargs)
    _gai_cache[key] = (now, out)
    if len(_gai_cache) > 300:
        _gai_cache.clear()
    return out
_socket.getaddrinfo = _gai_cached

PORT = 8002
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
HIST = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
TX_Q = "http://qt.gtimg.cn/q="
TX_T = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code="
FN = "https://np-listapi.eastmoney.com/comm/web/getFastNewsList"
AN = "https://np-anotice-stock.eastmoney.com/api/security/ann"
SEARCH = "https://search-api-web.eastmoney.com/search/jsonp"
SUG = "https://searchapi.eastmoney.com/api/suggest/get"
SUG_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"

# ---- 轻量缓存 ----
_cache = {}
def cached(key, ttl, fn):
    now = _time.time()
    v = _cache.get(key)
    if v and now - v[0] < ttl:
        return v[1]
    out = fn()
    _cache[key] = (now, out)
    if len(_cache) > 400:  # 防无限增长
        for k in list(_cache.keys())[:100]:
            _cache.pop(k, None)
    return out

def _mk(code):
    """拆出市场前缀，显式 sh/sz 优先；否则按首位判断。"""
    c = str(code).strip().lower()
    if c[:2] in ("sh", "sz"):
        return c[:2], c[2:]
    d = c.replace("sh", "").replace("sz", "")
    return ("sh" if d.startswith(("6", "5", "9")) else "sz"), d

def secid(code):
    m, c = _mk(code)
    return ("1." if m == "sh" else "0.") + c

def txsym(code):
    m, c = _mk(code)
    return m + c

TX_K = "https://web.ifzq.gtimg.cn/appstock/app"
TX_ALT = ["https://proxy.finance.qq.com/ifzqgtimg/appstock/app"]
_em_down_until = 0.0

def _tx_fmt_time(t):
    t = str(t)
    if len(t) >= 12 and t.isdigit():
        return t[0:4] + "-" + t[4:6] + "-" + t[6:8] + " " + t[8:10] + ":" + t[10:12]
    return t

def _tx_kline(code, klt=101, limit=400):
    """腾讯 K 线兜底：日/周/月 fqkline，1/5/15/30/60 分 mkline（前复权）。"""
    sym = txsym(code)
    if klt in (101, 102, 103):
        per = {101: "day", 102: "week", 103: "month"}[klt]
        path = "/fqkline/get?param=%s,%s,,,%d,qfq" % (sym, per, limit)
        arr_key = "qfq" + per
    elif klt in (1, 5, 15, 30, 60):
        path = "/kline/mkline?param=%s,m%d,,%d" % (sym, klt, limit)
        arr_key = "m%d" % klt
    else:
        return None
    urls = [TX_K.rstrip("/") + path] + [b.rstrip("/") + path for b in TX_ALT]
    d = None; last = None
    for url in urls:
        for _ in range(2):
            try:
                d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=10).read().decode("utf-8", "ignore"))
                break
            except Exception as e:
                last = e
                _time.sleep(0.3)
        if d is not None:
            break
    if d is None:
        raise last
    node = (d.get("data") or {}).get(sym) or {}
    arr = node.get(arr_key) or []
    if not arr and klt in (101, 102, 103):
        arr = node.get({101: "day", 102: "week", 103: "month"}[klt]) or []
    out = []
    for row in arr:
        if len(row) < 6:
            continue
        date = _tx_fmt_time(row[0]) if klt in (1, 5, 15, 30, 60) else row[0]
        out.append({"date": date, "open": float(row[1]), "close": float(row[2]),
                    "high": float(row[3]), "low": float(row[4]), "vol": float(row[5])})
    name = code
    try:
        qt = node.get("qt")
        if isinstance(qt, dict) and qt:
            v = qt.get(sym) or list(qt.values())[0]
            if isinstance(v, list) and len(v) > 1:
                name = v[1]
    except Exception:
        pass
    if limit and len(out) > limit:
        out = out[-limit:]
    return {"code": code, "name": name, "klines": out}

def kline(code, klt=101, fqt=1, limit=400):
    global _em_down_until
    last = None
    # 腾讯优先（HTTP 快且容器里稳），东财兜底
    try:
        r = _tx_kline(code, klt, limit)
        if r and r.get("klines"):
            return r
    except Exception as e:
        last = e
    sid = secid(code)
    url = "%s?secid=%s&klt=%d&fqt=%d&beg=0&end=20500101&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57" % (HIST, sid, klt, fqt)
    if _time.time() >= _em_down_until:
        for _ in range(2):
            try:
                req = urllib.request.Request(url, headers=UA)
                d = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "ignore"))
                dd = d.get("data") or {}
                out = []
                for k in (dd.get("klines") or []):
                    p = k.split(",")
                    out.append({"date": p[0], "open": float(p[1]), "close": float(p[2]),
                                "high": float(p[3]), "low": float(p[4]), "vol": float(p[5])})
                if limit and len(out) > limit:
                    out = out[-limit:]
                if out:
                    return {"code": code, "name": dd.get("name", code), "klines": out}
            except Exception as e:
                last = e
                _time.sleep(0.5)
        _em_down_until = _time.time() + 300  # 东财挂了，5 分钟内别再硬试
    raise last or Exception("kline failed")

def _f(p, i):
    try:
        return float(p[i])
    except Exception:
        return None

def _quote_from_p(code, p):
    if len(p) < 38:
        raise Exception("quote empty (停牌/无效?)")
    bids = [{"p": _f(p, 9 + 2 * i), "v": _f(p, 10 + 2 * i)} for i in range(5)]
    asks = [{"p": _f(p, 19 + 2 * i), "v": _f(p, 20 + 2 * i)} for i in range(5)]
    return {"code": code, "name": p[1], "price": _f(p, 3), "prev": _f(p, 4), "open": _f(p, 5),
            "vol": _f(p, 6), "high": _f(p, 33), "low": _f(p, 34),
            "chg": _f(p, 31), "pct": _f(p, 32), "time": p[30],
            "amount": (_f(p, 37) or 0) * 10000, "bids": bids, "asks": asks}

def quote(code):
    raw = urllib.request.urlopen(urllib.request.Request(TX_Q + txsym(code), headers=UA), timeout=10).read().decode("gbk", "ignore")
    m = re.search(r'="(.*)"', raw)
    p = m.group(1).split("~") if m else []
    return _quote_from_p(code, p)

def quotes_batch(codes):
    """腾讯批量报价：一次 HTTP 拿多只，HTTP 比 HTTPS 快很多（尤其批量）。"""
    cs = [str(c) for c in codes if c][:30]
    if not cs:
        return []
    if len(cs) == 1:
        try:
            return [quote(cs[0])]
        except Exception:
            return []
    syms = ",".join(txsym(c) for c in cs)
    try:
        raw = urllib.request.urlopen(urllib.request.Request(TX_Q + syms, headers=UA), timeout=12).read().decode("gbk", "ignore")
    except Exception:
        out = []
        for c in cs:
            try:
                out.append(quote(c))
            except Exception:
                pass
        return out
    out = []
    for c in cs:
        sym = txsym(c)
        m = re.search(r'v_' + re.escape(sym) + r'="([^"]*)"', raw)
        if not m:
            continue
        try:
            out.append(_quote_from_p(c, m.group(1).split("~")))
        except Exception:
            pass
    return out

def trends(code):
    sym = txsym(code)
    d = json.loads(urllib.request.urlopen(urllib.request.Request(TX_T + sym, headers=UA), timeout=10).read().decode("utf-8", "ignore"))
    node = (d.get("data") or {}).get(sym) or {}
    arr = ((node.get("data") or {}).get("data")) or []
    qt = None
    for v in ((node.get("qt") or {}).values()):
        if isinstance(v, list) and len(v) > 5:
            qt = v
            break
    out = []
    for s in arr:
        p = s.split()
        if len(p) >= 3:
            out.append({"t": p[0], "p": float(p[1]), "v": float(p[2]),
                        "a": float(p[3]) if len(p) > 3 else 0.0})
    return {"code": code, "points": out, "prev": (_f(qt, 4) if qt else None), "name": (qt[1] if qt else code)}

# ---- 指数条 ----
IDX = [("sh000001", "上证指数"), ("sz399001", "深证成指"), ("sz399006", "创业板指"), ("sh000688", "科创50")]
def indices():
    syms = ",".join(s for s, _ in IDX)
    raw = urllib.request.urlopen(urllib.request.Request(TX_Q + syms, headers=UA), timeout=10).read().decode("gbk", "ignore")
    out = []
    for s, nm in IDX:
        m = re.search(r'v_' + s + r'="(.*)"', raw)
        if not m:
            out.append({"code": s, "name": nm, "price": None}); continue
        p = m.group(1).split("~")
        out.append({"code": s, "name": p[1] or nm, "price": _f(p, 3), "prev": _f(p, 4),
                    "chg": _f(p, 31), "pct": _f(p, 32), "time": (p[30] if len(p) > 30 else "")})
    return {"list": out}

# ---- 7x24 快讯 ----
def fastnews(n=20):
    url = FN + "?client=web&biz=web_724&fastColumn=102&sortEnd=&pageSize=%d&req_trace=1" % n
    d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=12).read().decode("utf-8", "ignore"))
    data = d.get("data") or {}
    out = []
    for x in (data.get("fastNewsList") or []):
        out.append({"time": x.get("showTime", ""), "title": x.get("title", ""),
                    "summary": x.get("summary", ""), "code": x.get("code", "")})
    return {"list": out, "sortEnd": data.get("sortEnd", "")}

# ---- 个股公告 ----
def announcements(code, n=10):
    m, c = _mk(code)
    url = AN + "?sr=-1&page_size=%d&page_index=1&ann_type=A&client_source=web&stock_list=%s&f_node=0&s_node=0" % (n, c)
    h = dict(UA); h["Referer"] = "https://data.eastmoney.com/"; h["Accept"] = "application/json"; h["Connection"] = "close"
    d = None; last = None
    for _ in range(2):
        try:
            d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=8).read().decode("utf-8", "ignore"))
            break
        except Exception as e:
            last = e
            _time.sleep(1)
    if d is None:
        raise last
    out = []
    for x in (((d.get("data") or {}).get("list")) or []):
        art = x.get("art_code", "")
        out.append({"date": (x.get("notice_date") or "")[:10], "title": x.get("title_ch") or x.get("title") or "",
                    "url": ("https://data.eastmoney.com/notices/detail/%s/%s.html" % (c, art)) if art else ""})
    return {"list": out, "code": c}

# ---- 个股新闻 ----
def stocknews(code, n=10):
    m, c = _mk(code)
    param = {"uid": "", "keyword": c, "type": ["cmsArticleWebOld"], "client": "web", "clientType": "web",
             "clientVersion": "curr",
             "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "default", "pageIndex": 1,
                                            "pageSize": n, "preTag": "", "postTag": ""}}}
    url = SEARCH + "?cb=x&param=" + urllib.parse.quote(json.dumps(param, ensure_ascii=False))
    h = dict(UA); h["Referer"] = "https://so.eastmoney.com/"
    txt = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=15).read().decode("utf-8", "ignore").strip()
    if txt.startswith("x("):
        txt = txt[2:]
    if txt.endswith(")"):
        txt = txt[:-1]
    d = json.loads(txt)
    out = []
    for x in (((d.get("result") or {}).get("cmsArticleWebOld")) or []):
        out.append({"date": x.get("date", ""), "title": x.get("title", ""),
                    "media": x.get("mediaName", ""), "url": x.get("url", "")})
    return {"list": out, "code": c}

def article(url, n=12000):
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    if not host.endswith("eastmoney.com"):
        raise Exception("域名不允许")
    h = dict(UA); h["Referer"] = "https://www.eastmoney.com/"; h["Connection"] = "close"
    raw = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=12).read()
    try:
        page = raw.decode("utf-8")
    except Exception:
        page = raw.decode("gbk", "ignore")
    t = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
    title = _html.unescape(re.sub(r"<[^>]+>", "", t.group(1))).strip() if t else ""
    page2 = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", page, flags=re.S | re.I)
    body = ""
    pats = [
        r'<div[^>]*id=["\']?ContentBody["\']?[^>]*>(.*?)</div>',
        r'<div[^>]*class=["\'][^"\']*(?:txtinfos|article-body|newsContent|articleContent|content)[^"\']*["\'][^>]*>(.*?)</div>',
    ]
    for pat in pats:
        m = re.search(pat, page2, re.S | re.I)
        if m:
            body = m.group(1); break
    if not body:
        m = re.search(r"<body[^>]*>(.*?)</body>", page2, re.S | re.I)
        body = m.group(1) if m else page2
    body = re.sub(r"<br\s*/?>", "\n", body, flags=re.I)
    body = re.sub(r"</p>", "\n", body, flags=re.I)
    text = _html.unescape(re.sub(r"<[^>]+>", "", body))
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()
    return {"title": title, "text": text[:n], "url": url}

def _ema(vals, n):
    k = 2.0 / (n + 1); out = []; e = None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out

def _rsi(closes, n=14):
    if len(closes) <= n: return None
    g = []; l = []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]
        g.append(d if d > 0 else 0.0); l.append(-d if d < 0 else 0.0)
    ag = sum(g[:n]) / n; al = sum(l[:n]) / n
    for i in range(n, len(g)):
        ag = (ag * (n-1) + g[i]) / n; al = (al * (n-1) + l[i]) / n
    if al == 0: return 100.0
    return 100.0 - 100.0 / (1 + ag / al)

def _macd(closes):
    e12 = _ema(closes, 12); e26 = _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    hist = [(a - b) * 2 for a, b in zip(dif, dea)]
    return dif, dea, hist

# 量化评分：双均线+MACD+RSI+量比+动量+波动（开源指标同款公式）
def quant(code):
    k = kline(code, 101, 1, 400)
    ks = k.get("klines") or []
    if len(ks) < 30: raise Exception("数据不足")
    closes = [x["close"] for x in ks]; highs = [x["high"] for x in ks]; vols = [x["vol"] for x in ks]
    last = closes[-1]; n = len(closes)
    def ma(m): return (sum(closes[-m:]) / m) if n >= m else None
    ma5, ma10, ma20, ma60 = ma(5), ma(10), ma(20), ma(60)
    def mom(m):
        if n <= m or not closes[-1-m]: return None
        return (last - closes[-1-m]) / closes[-1-m] * 100
    mom5, mom20 = mom(5), mom(20)
    rsi = _rsi(closes, 14)
    dif, dea, hist = _macd(closes)
    DIF, DEA, HIS = dif[-1], dea[-1], hist[-1]
    hist_up = len(hist) > 1 and hist[-1] > hist[-2]
    vol5 = sum(vols[-5:]) / 5.0
    vol20 = (sum(vols[-20:]) / 20.0) if n >= 20 else vol5
    vr = (vol5 / vol20) if vol20 else None
    rets = [(closes[i] - closes[i-1]) / closes[i-1] for i in range(max(1, n-20), n) if closes[i-1]]
    mean = sum(rets) / len(rets); var = sum((r - mean) ** 2 for r in rets) / len(rets)
    vola = math.sqrt(var) * math.sqrt(252) * 100
    hi20 = max(highs[-20:]); dd = (hi20 - last) / hi20 * 100 if hi20 else 0
    score = 50.0; reasons = []
    if ma20:
        if last > ma20: score += 10; reasons.append("站上20日线")
        else: score -= 8; reasons.append("跌破20日线")
    if ma5 and ma10 and ma20:
        if ma5 > ma10 > ma20: score += 12; reasons.append("均线多头排列")
        elif ma5 < ma10 < ma20: score -= 10; reasons.append("均线空头排列")
    if ma60 and last > ma60: score += 5
    if mom20 is not None:
        if mom20 > 5: score += 8; reasons.append("20日 +%.1f%%" % mom20)
        elif mom20 < -5: score -= 8; reasons.append("20日 %.1f%%" % mom20)
    if DIF > DEA: score += 8; reasons.append("MACD 多头")
    else: score -= 6; reasons.append("MACD 空头")
    if hist_up and HIS > 0: score += 4; reasons.append("红柱放大")
    if rsi is not None:
        if rsi >= 70: score -= 6; reasons.append("RSI 超买 %.0f" % rsi)
        elif rsi <= 30: score += 4; reasons.append("RSI 超卖 %.0f" % rsi)
        else: score += (rsi - 50) * 0.2
    if vr:
        if vr > 1.3: score += 6; reasons.append("放量 %.2f倍" % vr)
        elif vr < 0.7: score -= 4; reasons.append("缩量 %.2f倍" % vr)
    if vola > 70: score -= 5; reasons.append("波动 %.0f%%" % vola)
    if dd > 12: score -= 5; reasons.append("距20日高回撤 %.0f%%" % dd)
    score = max(5.0, min(95.0, score))
    sig = "强" if score >= 70 else "偏多" if score >= 58 else "中性" if score >= 45 else "偏空" if score >= 32 else "弱"
    pct = ((last - closes[-2]) / closes[-2] * 100) if n >= 2 and closes[-2] else None
    res = {
        "code": code, "name": k.get("name", code), "price": round(last, 2),
        "pct": (round(pct, 2) if pct is not None else None),
        "score": round(score, 1), "signal": sig, "reasons": reasons[:6],
        "ind": {
            "ma5": round(ma5, 2) if ma5 else None, "ma10": round(ma10, 2) if ma10 else None,
            "ma20": round(ma20, 2) if ma20 else None, "ma60": round(ma60, 2) if ma60 else None,
            "rsi": round(rsi, 1) if rsi is not None else None,
            "dif": round(DIF, 3), "dea": round(DEA, 3), "macd": round(HIS, 3),
            "mom5": round(mom5, 2) if mom5 is not None else None,
            "mom20": round(mom20, 2) if mom20 is not None else None,
            "vol_ratio": round(vr, 2) if vr else None,
            "volatility": round(vola, 1), "drawdown": round(dd, 1),
        },
    }
    try:
        _st = strategies(ks)
        _c = _st["consensus"]
        res["strat"] = {"action": _c["action"], "score": _c["score"],
                        "buy": _c["buy"], "sell": _c["sell"], "hold": _c["hold"],
                        "bull": _c["bull"], "total": len(_st["strategies"]),
                        "avg_ret": _c["avg_ret"],
                        "top": [{"name": s["name"], "signal": s["signal"]} for s in _st["strategies"]]}
    except Exception:
        pass
    return res

# ============================================================
# 开源策略落地 · 参考 github.com/ringoshinnytech/tqsdk-strategies
# 双均线 / 海龟唐奇安 / RSI均值回归 / MACD趋势 / 动量突破 / 均线多头排列
# ============================================================
def _sma_series(vals, n):
    out = [None] * len(vals); s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out

def _atr_series(highs, lows, closes, n=20):
    out = [None] * len(closes); acc = None
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        acc = tr if acc is None else acc + (tr - acc) / n
        out[i] = acc
    return out

def _rsi_series(closes, n=14):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    g = []; l = []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g.append(max(d, 0.0)); l.append(max(-d, 0.0))
    ag = sum(g[:n]) / n; al = sum(l[:n]) / n
    def rv():
        return 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    out[n] = rv()
    for i in range(n, len(g)):
        ag = (ag * (n - 1) + g[i]) / n
        al = (al * (n - 1) + l[i]) / n
        out[i + 1] = rv()
    return out

def _t_turtle(highs, lows, closes, n1=20, n2=10):
    pos = 0; out = []
    for t in range(len(closes)):
        if t <= n1:
            out.append(pos); continue
        hi = max(highs[t - n1:t])
        lo = min(lows[t - n2:t]) if t >= n2 else None
        if pos == 0 and closes[t] > hi:
            pos = 1
        elif pos == 1 and lo is not None and closes[t] < lo:
            pos = 0
        out.append(pos)
    return out

def _t_ma(closes, fast=5, slow=20):
    a = _sma_series(closes, fast); b = _sma_series(closes, slow)
    return [1 if (a[i] is not None and b[i] is not None and a[i] > b[i]) else 0 for i in range(len(closes))]

def _t_rsi(closes, n=14, lo=30, hi=70):
    r = _rsi_series(closes, n); pos = 0; out = []
    for x in r:
        if x is not None:
            if pos == 0 and x < lo:
                pos = 1
            elif pos == 1 and x > hi:
                pos = 0
        out.append(pos)
    return out

def _t_macd(closes):
    dif, dea, _ = _macd(closes)
    return [1 if dif[i] > dea[i] else 0 for i in range(len(closes))]

def _t_mom(closes, n=20, th=2.0, filt=60):
    m = _sma_series(closes, filt); pos = 0; out = []
    for i in range(len(closes)):
        if i <= n or m[i] is None:
            out.append(pos); continue
        mom = (closes[i] - closes[i - n]) / closes[i - n] * 100 if closes[i - n] else 0
        if pos == 0 and mom > th and closes[i] > m[i]:
            pos = 1
        elif pos == 1 and (mom < 0 or closes[i] < m[i]):
            pos = 0
        out.append(pos)
    return out

def _t_arrange(closes):
    m5 = _sma_series(closes, 5); m10 = _sma_series(closes, 10)
    m20 = _sma_series(closes, 20); m60 = _sma_series(closes, 60)
    out = []
    for i in range(len(closes)):
        v = (m5[i], m10[i], m20[i], m60[i])
        out.append(1 if all(x is not None for x in v) and v[0] > v[1] > v[2] > v[3] else 0)
    return out

def _bt(closes, targets, fee=0.0015):
    eq = 1.0; pos = 0; entry = 0.0; trades = []; peak = 1.0; mdd = 0.0
    for t in range(1, len(closes)):
        if pos == 1 and closes[t - 1]:
            eq *= closes[t] / closes[t - 1]
        s = targets[t]
        if s == 1 and pos == 0:
            pos = 1; entry = closes[t]; eq *= (1 - fee)
        elif s == 0 and pos == 1:
            pos = 0; trades.append(closes[t] / entry - 1); eq *= (1 - fee)
        if eq > peak:
            peak = eq
        if peak > 0:
            mdd = max(mdd, (peak - eq) / peak)
    win = (sum(1 for x in trades if x > 0) / len(trades) * 100) if trades else None
    return {"ret": round((eq - 1) * 100, 1), "mdd": round(mdd * 100, 1),
            "trades": len(trades), "win": (round(win, 1) if win is not None else None)}

def _act(targets):
    if len(targets) < 2:
        return "观望"
    if targets[-1] == 1 and targets[-2] == 0:
        return "买入"
    if targets[-1] == 1:
        return "持有"
    if targets[-1] == 0 and targets[-2] == 1:
        return "卖出"
    return "观望"

def strategies(ks):
    if len(ks) < 70:
        raise Exception("K线不足70根，算不了策略")
    closes = [x["close"] for x in ks]; highs = [x["high"] for x in ks]; lows = [x["low"] for x in ks]
    n = len(closes); last = closes[-1]
    atr = _atr_series(highs, lows, closes, 20)[-1] or 0.0
    ma5 = _sma_series(closes, 5)[-1]; ma10 = _sma_series(closes, 10)[-1]
    ma20 = _sma_series(closes, 20)[-1]; ma60 = _sma_series(closes, 60)[-1]
    rsi = _rsi_series(closes, 14)[-1]
    dif, dea, _ = _macd(closes); DIF, DEA = dif[-1], dea[-1]
    hi20 = max(highs[-21:-1]); lo10 = min(lows[-11:-1]) if n >= 11 else min(lows[:-1])
    mom20 = (last - closes[-21]) / closes[-21] * 100 if n > 21 and closes[-21] else None

    def f(v, d=2):
        return ("%." + str(d) + "f") % v if v is not None else "—"

    out = []

    tg = _t_turtle(highs, lows, closes); s = _act(tg)
    if tg[-1] == 1:
        rz = "收盘 %s 站上20日高 %s，持多；跌破10日低 %s 离场" % (f(last), f(hi20), f(lo10))
    else:
        gap = (hi20 - last) / last * 100 if last else 0
        rz = "未破20日高 %s（还差 %s%%），突破才买；2ATR止损 %s" % (f(hi20), f(gap, 1), f(max(0.01, last - 2 * atr)))
    out.append({"key": "turtle", "name": "海龟·唐奇安20/10", "signal": s, "pos": tg[-1],
                "levels": {"entry": round(hi20, 2), "exit": round(lo10, 2), "stop": round(max(0.01, last - 2 * atr), 2)},
                "reason": rz, "backtest": _bt(closes, tg)})

    tg = _t_ma(closes); s = _act(tg)
    rz = "MA5 %s %s MA20 %s，%s" % (f(ma5), ">" if (ma5 or 0) > (ma20 or 0) else "<", f(ma20), "多头" if tg[-1] else "空头/震荡")
    out.append({"key": "ma", "name": "双均线 5/20", "signal": s, "pos": tg[-1],
                "levels": {"ma5": round(ma5, 2) if ma5 else None, "ma20": round(ma20, 2) if ma20 else None},
                "reason": rz, "backtest": _bt(closes, tg)})

    tg = _t_rsi(closes); s = _act(tg)
    rz = "RSI %s，%s" % (f(rsi, 1), "超卖区可试多" if (rsi or 50) < 30 else ("超买区减仓" if (rsi or 50) > 70 else "中性"))
    out.append({"key": "rsi", "name": "RSI14 均值回归", "signal": s, "pos": tg[-1],
                "levels": {"oversold": 30, "overbought": 70, "rsi": round(rsi, 1) if rsi is not None else None},
                "reason": rz, "backtest": _bt(closes, tg)})

    tg = _t_macd(closes); s = _act(tg)
    rz = "DIF %s %s DEA %s，%s" % (f(DIF, 3), ">" if DIF > DEA else "<", f(DEA, 3), "多头" if DIF > DEA else "空头")
    out.append({"key": "macd", "name": "MACD 12/26/9", "signal": s, "pos": tg[-1],
                "levels": {"dif": round(DIF, 3), "dea": round(DEA, 3)},
                "reason": rz, "backtest": _bt(closes, tg)})

    tg = _t_mom(closes); s = _act(tg)
    rz = "20日动量 %s%%%s" % (f(mom20, 1) if mom20 is not None else "—", "，站上MA60" if (ma60 and last > ma60) else "，未站上MA60")
    out.append({"key": "mom", "name": "动量突破 20/60", "signal": s, "pos": tg[-1],
                "levels": {"momentum20": round(mom20, 2) if mom20 is not None else None, "ma60": round(ma60, 2) if ma60 else None},
                "reason": rz, "backtest": _bt(closes, tg)})

    tg = _t_arrange(closes); s = _act(tg)
    rz = "MA5>MA10>MA20>MA60 多头排列" if tg[-1] else "均线未多头排列"
    out.append({"key": "arrange", "name": "多头排列", "signal": s, "pos": tg[-1],
                "levels": {"ma5": round(ma5, 2) if ma5 else None, "ma10": round(ma10, 2) if ma10 else None,
                           "ma20": round(ma20, 2) if ma20 else None, "ma60": round(ma60, 2) if ma60 else None},
                "reason": rz, "backtest": _bt(closes, tg)})

    bull = sum(x["pos"] for x in out)
    ratio = bull / len(out)
    if ratio >= 0.83: act = "强多"
    elif ratio >= 0.5: act = "偏多"
    elif ratio > 0.17: act = "纠结"
    else: act = "偏空"
    buy = sum(1 for x in out if x["signal"] == "买入")
    sell = sum(1 for x in out if x["signal"] == "卖出")
    avg_ret = sum(x["backtest"]["ret"] for x in out) / len(out)
    best = max(out, key=lambda x: x["backtest"]["ret"])
    return {"asof": ks[-1].get("date"), "bars": n, "price": round(last, 2), "atr": round(atr, 3),
            "consensus": {"action": act, "score": round(ratio * 100), "bull": bull,
                          "bear": len(out) - bull, "buy": buy, "sell": sell,
                          "hold": len(out) - buy - sell, "avg_ret": round(avg_ret, 1),
                          "best": best["name"], "best_ret": best["backtest"]["ret"]},
            "strategies": out,
            "ind": {"ma5": round(ma5, 2) if ma5 else None, "ma20": round(ma20, 2) if ma20 else None,
                    "ma60": round(ma60, 2) if ma60 else None,
                    "rsi": round(rsi, 1) if rsi is not None else None,
                    "dif": round(DIF, 3), "dea": round(DEA, 3),
                    "momentum20": round(mom20, 2) if mom20 is not None else None}}

# ---- 搜索联想 ----
def suggest(q, n=10):
    url = SUG + "?input=%s&type=14&token=%s&count=%d" % (urllib.parse.quote(q), SUG_TOKEN, n)
    d = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=10).read().decode("utf-8", "ignore"))
    data = (((d.get("QuotationCodeTable") or {}).get("Data")) or [])
    out = []
    for x in data:
        qid = x.get("QuoteID", "") or ""
        out.append({"code": x.get("Code", ""), "name": x.get("Name", ""),
                    "type": x.get("SecurityTypeName", ""), "quoteid": qid,
                    "market": ("sh" if qid.startswith("1.") else ("sz" if qid.startswith("0.") else ""))
                    if "." in qid else ""})
    return {"list": out[:n]}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
    def _json(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def _err(self, e):
        self.send_response(500)
        self._cors()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(("ERR: " + str(e)).encode())
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        code = (q.get("code", [""])[0] or "").strip()
        try:
            if u.path == "/api/kline":
                try:
                    klt = int(q.get("klt", ["101"])[0])
                except Exception:
                    klt = 101
                try:
                    lim = max(20, min(1000, int(q.get("limit", ["400"])[0])))
                except Exception:
                    lim = 400
                return self._json(kline(code, klt, 1, lim))
            if u.path == "/api/quote":
                return self._json(quote(code))
            if u.path == "/api/trends":
                return self._json(trends(code))
            if u.path == "/api/quotes":
                cs = [x.strip() for x in (q.get("codes", [""])[0] or "").split(",") if x.strip()]
                return self._json(quotes_batch(cs))
            if u.path == "/api/indices":
                return self._json(cached("indices", 20, indices))
            if u.path == "/api/fastnews":
                return self._json(cached("fastnews", 30, lambda: fastnews(20)))
            if u.path == "/api/ann":
                return self._json(cached("ann:" + code, 60, lambda: announcements(code)))
            if u.path == "/api/news":
                return self._json(cached("news:" + code, 60, lambda: stocknews(code)))
            if u.path == "/api/article":
                au = (q.get("url", [""])[0] or "").strip()
                if not au:
                    return self._json({"error": "缺少 url"})
                return self._json(cached("art:" + au, 300, lambda: article(au)))
            if u.path == "/api/quant":
                raw = (q.get("codes", [""])[0] or q.get("code", [""])[0] or "")
                cs = [x.strip() for x in raw.split(",") if x.strip()]
                if not cs:
                    return self._json({"error": "缺少 code"})
                if len(cs) == 1:
                    c = cs[0]
                    try:
                        return self._json(cached("q:" + c, 120, lambda: quant(c)))
                    except Exception as e:
                        return self._json({"code": c, "error": str(e)})
                out = []
                for c in cs[:12]:
                    try:
                        out.append(cached("q:" + c, 120, lambda c=c: quant(c)))
                    except Exception as e:
                        out.append({"code": c, "error": str(e)})
                return self._json(out)
            if u.path == "/api/strategy":
                if not code:
                    return self._json({"error": "缺少 code"})
                def _st(c=code):
                    k = kline(c, 101, 1, 400)
                    r = strategies(k.get("klines") or [])
                    r["code"] = c; r["name"] = k.get("name", c)
                    return r
                try:
                    return self._json(cached("st:" + code, 180, _st))
                except Exception as e:
                    return self._json({"code": code, "error": str(e)})
            if u.path == "/api/bot":
                try:
                    import bot
                    return self._json(cached("bot", 8, bot.summary))
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
            if u.path == "/api/aggr":
                try:
                    import bot_aggr
                    return self._json(cached("aggr", 8, bot_aggr.summary))
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
            if u.path == "/api/x":
                try:
                    import os as _os, botx
                    names = sorted(f[:-5] for f in _os.listdir(botx.PROF_DIR) if f.endswith(".json"))
                    out = []
                    for n in names:
                        try:
                            out.append(cached("x:" + n, 8, lambda n=n: botx.summary(n)))
                        except Exception as e:
                            out.append({"bot": n, "ok": False, "error": str(e)})
                    return self._json(out)
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
            if u.path.startswith("/api/x/"):
                try:
                    nm = u.path[len("/api/x/"):].strip("/")
                    if not re.fullmatch(r"[a-z0-9_]{2,12}", nm):
                        return self._json({"ok": False, "error": "bad bot"})
                    import botx
                    return self._json(cached("x:" + nm, 8, lambda: botx.summary(nm)))
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
            if u.path == "/api/suggest":
                qq = (q.get("q", [""])[0] or "").strip()
                if not qq:
                    return self._json({"list": []})
                return self._json(cached("sug:" + qq, 30, lambda: suggest(qq)))
            if u.path == "/api/watch":
                try:
                    wl = json.load(open("/root/amcp/sim/watchlist.json"))
                except Exception:
                    wl = {"codes": []}
                return self._json({"codes": wl.get("codes", [])})
        except Exception as e:
            return self._err(e)
        if u.path == "/echarts.min.js":
            try:
                with open("/root/amcp/sim/echarts.min.js", "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=604800")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            except Exception as e:
                return self._err(e)
        if u.path in ("/", "/index.html"):
            try:
                with open("/root/amcp/sim/index.html", "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            except Exception as e:
                return self._err(e)
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"not found")
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/watch":
            try:
                n = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(n).decode("utf-8", "ignore") if n else "{}"
                d = json.loads(body or "{}")
                cs = [str(c) for c in (d.get("codes") or []) if c][:50]
                json.dump({"codes": cs, "ts": _time.time()},
                          open("/root/amcp/sim/watchlist.json", "w"), ensure_ascii=False)
                return self._json({"ok": True, "count": len(cs)})
            except Exception as e:
                return self._err(e)
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"not found")

if __name__ == "__main__":
    print("sim server on 0.0.0.0:%d" % PORT, flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
