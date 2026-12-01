# 参考数据与实时 Basis/IRR 接入指南

## 数据流

外部调度每天北京时间 12:00 从 DolphinDB 刷新参考数据，整体发布到 SQLite。Redpanda normalized Topic 提供期货价格和债券收益率，行情适配器将这些字段转换成计算输入。实时服务使用 Python 参考数据接口获取 `CalculationBundle`，再交给计算器。Basis、Carry、Net Basis、IRR 和 CTD 可以共用一次读取结果。

[每日刷新与 SQLite 读取](参考数据每日刷新与读取.md)

## 参考数据字段

| 源表 | 查询范围 | 计算字段 |
|---|---|---|
| `t_metadata_treasury_bond_futures_contract` | `valid_time_begin` 分区，自动发现已上市且尚未完成交割的 TS、TF、T、TL 实际合约 | 合约代码 `code`，交割窗口 `start_delivery_date` 和 `last_delivery_date`，最后交易日 `last_trade_date`，券篮子 `delivery_treasury_bond` |
| `t_metadata_bond` | `valid_time_begin` 分区，限定券篮子的债券 | `face_value` 面值，`coupon_rate` 票息百分数，`coupon_payment_frequency` 付息频率，`value_date` 起息日，`maturity_date` 到期日，`day_count` 日计数规则 |
| `tcb_bond_eval` | `IMP_DATE` 分区，限定券篮子与中债推荐口径，默认回看 31 天 | `NETPRICE` 净价、`FULLPRICE` 全价，均为每百元面值，`YIELD` 为十进制到期收益率 |
| `t_mdm_benchmark_ir` | `update_time` 分区，查询 `FDR001`、`FDR007`、`FDR014` | 报价日期、源更新时间、期限和利率，FDR 百分数除以 100 |
| `t_mdm_benchmark_shibor` | `quote_date` 分区，查询隔夜、1 周和 2 周 | 报价日期、源更新时间、期限和利率 |

券篮子中的 `bankCode` 对应债券代码，`conversionFactor` 对应计算使用的交易所 CF。源表的 `valid_time_end` 用于审计。债券票息百分数转换成十进制，例如 2.28 转为 0.0228。债券模型适用于固定利率附息国债，日计数规则包括 `ACT/ACT` 和 `A/365`。

资金期限按计算日至首次交割日的天数在 1、7、14 中就近选取。同期限优先使用 FDR，缺失时用 Shibor。调用方也可以显式传入十进制 `capital_rate`，例如 `Decimal("0.014")` 表示 1.4%。

## Redpanda 行情映射

| normalized Topic | 输入字段 | 处理方式 |
|---|---|---|
| `md.normalized.future.snapshot.v1` | `payload.IssueCode`、`LastPrice`、`BidPrice[0]`、`AskPrice[0]` | `OnMDSnap` 价格除以 10000，`OnFloatMDSnap` 使用原价 |
| `md.normalized.bond.quote.v1` | `payload.IssueCode`、`qualified_sides`、`StAsk`、`StBid` | 仅处理声明为有效的报价侧，`PriceType` 须为 9，`MDEntryPx` 除以 100 后作为 YTM |
| `md.normalized.bond.trade.v1` | `payload.IssueCode`、`PriceType`、`MDEntryPx` | `PriceType` 须为 9，`MDEntryPx` 除以 100 后作为 YTM |

所有事件时间需要时区，内部统一为 Asia/Shanghai。期货可用 `ActionDate` 和 `ActionTime` 补充缺失的 `source_event_time`。银行间债券代码补 `.IB`，保留前导零。适配器拒绝无效收益率类型、非有限数值和 `-1` 哨兵。

期货价格支持 `last`、`mid`、`bid` 和 `ask`。选择的价格缺失时返回错误。报价两侧各自生成结果。跨经纪商聚合需要业务层确定数量、结算和时效规则。

## 计算口径

`F` 为期货价格，`CF` 为交易所转换因子，`r` 为资金成本，`D` 为计算日至交割日的天数。计算器用 `tea-bond` 根据实时 YTM 得到全价 `P_dirty`、净价 `P_clean` 和应计利息。交割日应计为 `AI_d`，计算日应计为 `AI_t`，期间票息为 `C`，`W = Σ coupon × (delivery - coupon_date) / 365`。默认使用首次交割日，也可指定交割窗口内的日期。

```text
Invoice Price = F × CF + AI_d
Basis         = P_clean - F × CF
Carry         = (AI_d - AI_t + C) + r × (W - P_dirty × D / 365)
Net Basis     = Basis - Carry
IRR           = (Invoice Price + C - P_dirty) / (P_dirty × D / 365 - W)
```

`select_ctd()` 返回净基差最小和 IRR 最大的候选券及两种选择是否一致。参与比较的结果需采用同一合约、期货价格模式、交割日和资金成本。行情选取应采用一致的时间和报价侧策略。

## Python 接入

```python
from datetime import datetime
from zoneinfo import ZoneInfo

from bond_reference_data import build_repository
from bond_reference_data.realtime import RealtimeCalculationService

repository = build_repository()
now = datetime.now(ZoneInfo("Asia/Shanghai"))
bundle = repository.get_published_calculation_bundle("T2703", now)

service = RealtimeCalculationService(repository)
quote_results = service.calculate_quote(future_event, quote_event, price_mode="mid")
trade_result = service.calculate_trade(future_event, trade_event, price_mode="last")
```

跨进程接入可直接使用 SQLite 的 `latest_*` 视图。实时服务以两条行情中较晚的时间为计算时点。早于当前批次发布时间的事件会收到 `ReferenceDataUnavailable`。旧批次超过下一次计划刷新时点时，结果带 `reference_data_stale`；估值日期早于行情时带 `reference_valuation_older_than_market_event`；两条行情相差超过 60 秒时带 `market_event_time_skew_gt_60s`。

发布首批数据后可运行本地示例。参考数据来自 SQLite，示例期货价格和债券报价由代码构造。

```powershell
python examples/calculate_from_normalized_events.py --future-code T2703 --price-mode mid
```
