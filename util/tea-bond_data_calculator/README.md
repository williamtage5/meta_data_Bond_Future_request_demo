# tea-bond_data_calculator

这是一个按主题拆分的 `tea-bond` 计算 Demo 集合。每个目录都使用小规模、手工构造的数据，说明输入字段、调用方法、输出结果和基本校验。

## 运行环境

```bash
python -m venv .venv
.venv\\Scripts\\python.exe -m pip install tea-bond pandas polars
```

部分批量示例还需要 `pandas`，基础示例不需要 Wind。示例中的债券数据均为手工数据，可直接替换为自己的 JSON/CSV 数据。

## 示例目录

| 目录 | 内容 |
|---|---|
| `01_bond_price_ytm` | 净价、全价与 YTM 互算 |
| `02_accrued_interest_coupon_dates` | 应计利息、付息日与剩余付息 |
| `03_duration_dv01` | 麦考利久期、修正久期、DV01 |
| `04_conversion_factor` | 国债期货转换因子 |
| `05_deliverable_bonds` | 可交割券判断与筛选 |
| `06_basis_carry_irr` | 基差、期现价差、Carry、净基差、IRR |
| `07_dv_neutral_basis` | DV 中性转换因子与净基差 |
| `08_bond_trade_pnl` | 债券交易和持仓盈亏 |
| `09_batch_calculation` | 批量债券计算 |

建议按目录编号顺序阅读和运行。完整的指标、公式和输入输出设计见 [`docs/计算指标实现方案.md`](docs/计算指标实现方案.md)。

统一约定：日期为 `YYYY-MM-DD`，利率使用小数（2.115% 写作 `0.02115`），价格按每百元面值表示。
