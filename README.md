# 模拟量化交易系统 · 源码包

2026-12-02 导出版本。纯 Python 标准库实现，无需第三方依赖。

## 目录

```
bot.py              稳健策略（周赛机器人）
bot_aggr.py         激进策略
botx.py             通用多策略引擎（cppi / mom / rev / brk / ai 五套共用）
app.py              本地 HTTP 服务：K线、分时、盘口、报价、量化诊断、策略摘要
daily.py            每日汇总任务
index.html          前端（单页，WebView 直接加载）
echarts.min.js      本地图表库（前端依赖）
profiles/           其余五套策略的配置（cppi / mom / rev / brk / ai）
bot-config.json     稳健策略参数
aggr-config.json    激进策略参数

backtest_ai.py          状态自适应策略日线回测器
backtest_t*.py          ORB 做 T 回测与参数扫描
verify_t*.py            做 T 策略核对脚本
test_t_end2end.py       做 T 端到端用例

RULES.md                交易规则（T+1、费用、涨跌停等）
STRATEGIES.md           七套策略速查
QUANT_FRAMEWORK.md      策略说明书（正式版）
QUANT_FULL_CHAIN.txt    全链路说明（数据、决策、自动化、LLM）
ai-journal.md           状态自适应策略的决策日志模板

systemd/                systemd 服务与定时器
open-check.sh           开盘核对脚本示例
```

## 运行环境

- Linux，Python 3.8+（仅标准库）
- 可访问公网行情接口（腾讯财经）
- 每个策略一个独立进程，由 systemd timer 调度

## 部署步骤

1. 把整个目录放到 `/root/amcp/sim`
2. 初始化账本（每个策略一次）：
   ```
   cd /root/amcp/sim
   python3 bot.py --init
   python3 bot_aggr.py --init
   for p in cppi mom rev brk ai; do python3 botx.py --profile $p --init; done
   ```
3. 安装服务：
   ```
   cp systemd/sim-*.service systemd/sim-*.timer /etc/systemd/system/
   systemctl daemon-reload
   systemctl enable --now sim-app sim-bot.timer sim-t.timer \
       sim-aggr.timer sim-aggr-t.timer \
       sim-x-cppi.timer sim-x-mom.timer sim-x-rev.timer sim-x-brk.timer sim-x-ai.timer
   ```
4. 打开 `http://127.0.0.1:8002` 查看前端

## 常用命令

```
python3 bot.py --status                 # 稳健策略摘要
python3 bot_aggr.py --status            # 激进策略摘要
python3 botx.py --profile ai --status   # 单只策略摘要
python3 botx.py --profile ai --force --dry   # 强制跑一跳但不落盘
python3 backtest_ai.py --profile ai --json   # 回测
```

## 接口

| 路径 | 说明 |
|---|---|
| `/api/kline?code=&klt=` | K 线 |
| `/api/quote?code=` | 单只报价 |
| `/api/quotes?codes=` | 批量报价 |
| `/api/quant?code=` | 量化诊断（评分、指标、六策略共识） |
| `/api/bot` | 稳健策略摘要 |
| `/api/aggr` | 激进策略摘要 |
| `/api/x` | 全部通用引擎策略汇总 |
| `/api/x/<name>` | 单只（cppi / mom / rev / brk / ai） |

## 说明

- 全部为模拟撮合，不连接券商，不涉及真实资金。
- 费用按佣金万 2.5（最低 5 元）、卖出印花 0.05%、过户 0.001% 计算。
- 行情接口为公开网页接口，稳定性和频率限制不受控，生产使用请替换为合规数据源。
- `app.py` 中的建议搜索 token 为公开接口使用，非私人凭证。
- 四套经典策略参数未经完整回测，仅作同口径对照，详见 QUANT_FULL_CHAIN.txt 第八节。

## 架构

```
                    ┌──────────────────────────┐
   腾讯行情接口 ───▶ │  行情层：日线 / 分钟 / 五档 │
                    │  缓存 110s，多进程共享      │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  指标层：MA / RSI / MACD  │
                    │  ATR / 量比 / 波动 / 回撤  │
                    └────────────┬─────────────┘
                                 │ 综合评分 + 六策略共识
        ┌────────────────────────┼─────────────────────────┐
        │            │           │           │             │
   ┌────▼───┐  ┌─────▼────┐ ┌────▼────┐ ┌────▼────┐  ┌─────▼─────┐
   │ 稳健    │  │ 激进      │ │ CPPI    │ │ 动量轮动 │  │ 均值/突破  │
   │ 3仓30% │  │ 6仓15%   │ │ 动态仓位 │ │ 3仓30%  │  │ 4-5仓     │
   └────┬───┘  └─────┬────┘ └────┬────┘ └────┬────┘  └─────┬─────┘
        │            │           │           │             │
        └────────────┴──────┬────┴───────────┴─────────────┘
                            │ 独立账本 / 独立锁 / 独立 timer
                    ┌───────▼────────┐
                    │  HTTP 服务 8002 │──▶ Web App / Android 壳
                    └────────────────┘
```

## 策略一览

| 策略 | 核心逻辑 | 持仓 | 单票 | 止盈/止损 |
|---|---|---|---|---|
| 稳健 | 综合评分 + 六策略共识，≥55 买 | 3 | 30% | 12% / 6% |
| 激进 | 评分 + 动量 + 量比，≥50 买，分批建仓 | 6 | 15% | 8% / 5% |
| CPPI | 敞口 = 3×(净值−9000)/净值 | 5 | 20% | 10% / 6% |
| 动量轮动 | 20 日涨幅前 3，09:35 调仓 | 3 | 30% | 15% / 8% |
| 均值回归 | RSI<30 + 回撤≥6% | 5 | 18% | 8% / 5% |
| 唐奇安突破 | 破 20 日高 + 量比≥1.2，2×ATR 止损 | 4 | 22% | 20% / 7% |
| 状态自适应 | 市场广度切进攻/中性/防守 | 3/3/1 | 45/18/15% | 25% / 10% |

另有日内做 T（开盘区间突破，ORB），对底仓做 T+0 增强，不改变隔夜仓位。

## 回测

- 口径：日线，收盘信号、次日开盘成交，含佣金/印花/过户与整手约束
- 样本：2026-02-24 ~ 2026-11-30（189 个交易日，23 只标的）
- 状态自适应基线：收益 +3.16%，最大回撤 11.28%，84 笔，胜率 31.7%

## 免责声明

本项目为个人学习与研究用的模拟交易系统，不构成任何投资建议。所有成交均为本地模拟，不接入券商、不涉及真实资金。行情来自公开网页接口，可用性与合规性不作保证。

## License

MIT
