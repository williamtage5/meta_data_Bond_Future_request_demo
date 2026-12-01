from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import polars as pl
    from pybond.pnl import Fee, calc_bond_trade_pnl
except ImportError as exc:
    raise SystemExit("请先安装 tea-bond 和 polars：pip install tea-bond polars") from exc
from common.demo_utils import bond_from_dict, load_json

folder = Path(__file__).parent
frame = pl.read_csv(folder / "trade_data.csv").with_columns(
    pl.col("settle_time").str.to_date()
)
# 保存到本地缓存，避免示例依赖 Wind。
bond = bond_from_dict(load_json(folder / "bond_data.json"))
bond.save(folder / "bond_info")
expr = calc_bond_trade_pnl(
    symbol=pl.lit("240006.IB"), settle_time="settle_time", qty="qty", clean_price="clean_price",
    clean_close="clean_close", capital_rate="capital_rate", capital_spread="capital_spread",
    bond_info_path=str(folder / "bond_info"), fee=Fee.percent(0.0001),
)
out = frame.with_columns(result=expr).unnest("result")
out.write_csv(folder / "result.csv")
print(out)
