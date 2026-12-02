#!/usr/bin/env python3
# 每日本地扒数据：快讯 / 指数 / 自选股公告+新闻，落盘归档，供复盘和缓存预热
import json, os, time, urllib.request
from datetime import datetime

BASE = "http://127.0.0.1:8002"
DIR = "/root/amcp/sim/data"
WL = "/root/amcp/sim/watchlist.json"
DEFAULT = ["600172", "000001", "300750", "600519"]

os.makedirs(DIR, exist_ok=True)

def get(path, timeout=30, tries=3):
    last = None
    for _ in range(tries):
        try:
            return json.loads(urllib.request.urlopen(BASE + path, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception as e:
            last = e
            time.sleep(2)
    return {"error": str(last)}

codes = []
try:
    wl = json.load(open(WL))
    codes = [str(c) for c in wl.get("codes", []) if c][:20]
except Exception:
    pass
if not codes:
    codes = DEFAULT

out = {
    "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "fastnews": get("/api/fastnews"),
    "indices": get("/api/indices"),
    "stocks": {},
}
for c in codes:
    out["stocks"][c] = {"ann": get("/api/ann?code=" + c, 25), "news": get("/api/news?code=" + c, 25)}
    time.sleep(0.8)

day = datetime.now().strftime("%Y%m%d")
for fn in ("daily-%s.json" % day, "latest.json"):
    with open(os.path.join(DIR, fn), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)

# 只留最近 30 份
import glob
files = sorted(glob.glob(os.path.join(DIR, "daily-*.json")))
for f in files[:-30]:
    try:
        os.remove(f)
    except Exception:
        pass

ok_ann = sum(1 for c in out["stocks"] if (out["stocks"][c].get("ann") or {}).get("list"))
ok_news = sum(1 for c in out["stocks"] if (out["stocks"][c].get("news") or {}).get("list"))
print("daily done", out["ts"], "codes", len(codes), "ann_ok", ok_ann, "news_ok", ok_news)
