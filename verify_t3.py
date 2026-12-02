#!/usr/bin/env python3
# 复核第三轮：vol2.0 附近的组合，选稳健默认值
import json, sys
sys.path.insert(0, "/root/amcp/sim")
from verify_t2 import run, d1, d5, base

combos = {
    "量2.0": {"vol_mult": 2.0},
    "量2.0+跳空2%": {"vol_mult": 2.0, "gap_max": 0.02},
    "量2.0+跳空1.5%": {"vol_mult": 2.0, "gap_max": 0.015},
    "量2.0+跳空2%+止损1.5%": {"vol_mult": 2.0, "gap_max": 0.02, "stop_pct": 0.015},
    "量2.0+跳空2%+止损2%": {"vol_mult": 2.0, "gap_max": 0.02, "stop_pct": 0.02},
    "量2.0+止损1.5%": {"vol_mult": 2.0, "stop_pct": 0.015},
    "量2.0+止损2%": {"vol_mult": 2.0, "stop_pct": 0.02},
    "量1.8+跳空2%+止损1.5%": {"vol_mult": 1.8, "gap_max": 0.02, "stop_pct": 0.015},
}
for tag, data, mb, om in [("1m·5日", d1, 30, 30), ("5m·22日", d5, 6, 6)]:
    print("=" * 26, tag)
    for name, over in combos.items():
        r = run(data, {**base, "min_bars": mb, "or_min": om, **over})
        print("%-24s total %7.2f n %3d win %3d mdd %7.2f 最差 %7.2f 去top2 %7.2f"
              % (name, r["total"], r["n"], r["win"], r["mdd"], r["worst"], r["ex_top2"]))
# 选定配置的按日明细
for tag, data, mb, om in [("1m·5日", d1, 30, 30), ("5m·22日", d5, 6, 6)]:
    r = run(data, {**base, "min_bars": mb, "or_min": om, "vol_mult": 2.0, "gap_max": 0.02, "stop_pct": 0.015})
    print(tag, "选定 量2.0+跳空2%+止损1.5% 按日:", json.dumps(r["days"], ensure_ascii=False, sort_keys=True))
    print("   按股:", json.dumps(r["per"], ensure_ascii=False))
