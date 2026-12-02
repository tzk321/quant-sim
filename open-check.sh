#!/bin/sh
# 2026-12-02 09:35 一次性开盘核对（激进侧首买）——只写日志，不推消息
LOG=/root/amcp/sim/open-check.log
cd /root/amcp/sim || exit 1
{
  echo "=============== $(date '+%F %T') OPEN CHECK ==============="
  echo "--- timers ---"
  systemctl is-active sim-bot.timer sim-t.timer sim-aggr.timer sim-aggr-t.timer 2>&1
  echo "--- aggr status ---"
  timeout 60 python3 bot_aggr.py --status 2>&1
  echo "--- aggr trades today (state) ---"
  python3 - <<'PY'
import json,datetime
try:
    st=json.load(open('/root/amcp/sim/aggr-state.json'))
    d=datetime.date.today().isoformat()
    tr=[t for t in st.get('trades',[]) if str(t.get('t','')).startswith(d)]
    print('today_trades',len(tr))
    for t in tr: print(t)
    print('pos',[(p['code'],p['sh'],p['cost']) for p in st.get('pos',{}).values()] if isinstance(st.get('pos'),dict) else st.get('pos'))
    print('cash',round(st.get('cash',0),2),'fees',round(st.get('fees',0),2))
    print('t_today',st.get('t',{}).get(d))
except Exception as e:
    print('state_err',repr(e))
PY
  echo "--- journal sim-aggr since today (tail 60) ---"
  timeout 30 journalctl -u sim-aggr -u sim-aggr-t --since today --no-pager 2>&1 | tail -60
  echo "--- grep traceback ---"
  timeout 30 journalctl -u sim-aggr -u sim-aggr-t --since today --no-pager 2>&1 | grep -iE 'traceback|exception|error' | tail -10
  echo "--- api ---"
  timeout 10 curl -sS --noproxy '*' --connect-timeout 4 -m 8 http://172.28.1.1:8002/api/aggr 2>&1 | head -c 800
  echo
  echo "=============== END $(date '+%F %T') ==============="
} >> "$LOG" 2>&1
