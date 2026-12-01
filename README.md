# 国债期货参考数据

## 1. 准备环境

1. 在 Windows 上安装并启动 **DDB Alohomora**，通过它打开 EasyConnect 并完成登录。项目通过本机 SOCKS5 代理 `127.0.0.1:1080` 连接内网 DolphinDB，也支持通过本机 HTTP 代理 `127.0.0.1:8888` 转发。[Alohomora 安装与使用说明](https://github.com/williamtage5/DDB_Alohomora)
2. 准备 Python 3.11 或更高版本。在项目根目录用相应的 Python 安装依赖：

   ```powershell
   python -m pip install -e . tzdata
   ```

3. 复制 `config.example.yaml` 为 `config.local.yaml`，填入 DolphinDB 连接信息。也可设置 `DDB_HOST`、`DDB_PORT`、`DDB_USERNAME` 和 `DDB_PASSWORD`。本项目未设置连接信息时，刷新程序会尝试复用同一项目包中已有的 EasyConnect 取数配置，也可用 `BOND_FUTURE_DDB_SETTINGS` 指定该配置文件。

## 2. 可以取到哪些数据

程序先找已上市且尚未完成交割的 TS、TF、T、TL 国债期货合约，再读取对应的可交割券名单。对券篮子中的现券去重后，批量补齐债券静态信息和估值。资金利率由全批共用。

| DolphinDB 库 | 源表 | 获取内容 |
|---|---|---|
| `dfs://ods_tsdb_m_liangrui` | `t_metadata_treasury_bond_futures_contract` | 合约代码、上市日、首次和最后交割日、最后交易日、可交割券名单及交易所转换因子 |
| `dfs://ods_tsdb_m_liangrui` | `t_metadata_bond` | 债券代码、面值、票息、付息频率、起息日、到期日、日计数规则 |
| `dfs://ods_tsdb_m_hengtai` | `tcb_bond_eval` | 中债推荐估值的净价、全价、到期收益率和实际估值日 |
| `dfs://ods_tsdb_m_liangrui` | `t_mdm_benchmark_ir` | FDR 的 1、7、14 天利率、报价日和源更新时间 |
| `dfs://ods_tsdb_m_liangrui` | `t_mdm_benchmark_shibor` | Shibor 隔夜、1 周、2 周利率、报价日和源更新时间 |

[完整取数流程与字段清单](docs/取数流程与字段清单.md)

## 3. 数据保存在哪里

默认保存到项目内的 `database/reference_data.sqlite3`。刷新成功时，SQLite 在同一个事务中替换当前批次。当天估值或资金数据缺失时，可使用窗口内最近可用值，查询视图会保留它们的实际日期。刷新失败时，上一成功批次仍可读取。

下游可直接读取 `latest_future_contracts`、`latest_deliverable_bonds`、`latest_bond_static`、`latest_bond_valuations` 和 `latest_funding_rates`。批次信息见 `latest_reference_batch`。

## 4. 使用两个 BAT

- **刷新数据。** 登录 EasyConnect 后，双击 `refresh_reference_data.bat`。每次会重新查询并更新 SQLite，同一天也可再次刷新。窗口会显示运行状态、发布时间和各表行数。BAT 会检查可用的 Python 环境，也可通过 `REFERENCE_DATA_PYTHON` 指定可执行文件。[刷新 BAT](refresh_reference_data.bat)
- **查看数据。** 双击 `view_reference_data.bat`，先看到当前批次概览。输入 `1` 查看期货合约及交割日，`2` 查看可交割券和转换因子，`3` 查看债券静态信息，`4` 查看中债估值，`5` 查看资金利率。按 Enter 回到概览，输入 `0` 退出。该入口只读本地 SQLite，断开 EasyConnect 也能查看。[查看 BAT](view_reference_data.bat)

[外部调度及 SQLite 读取说明](docs/参考数据每日刷新与读取.md)
