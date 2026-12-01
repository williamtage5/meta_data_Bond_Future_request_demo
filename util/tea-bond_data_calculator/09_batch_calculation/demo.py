from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import pandas as pd
except ImportError as exc:
    raise SystemExit("请先安装 pandas：pip install pandas") from exc
from common.demo_utils import as_date, bond_from_dict

folder = Path(__file__).parent
bonds = pd.read_csv(folder / "bonds_data.csv")
rows = []
for _, row in bonds.iterrows():
    bond = bond_from_dict(row.to_dict())
    d, ytm = as_date(row["trade_date"]), float(row["ytm"])
    rows.append({"bond_code": row["bond_code"], "clean_price": bond.clean_price(ytm, d),
                 "dirty_price": bond.dirty_price(ytm, d), "duration": bond.duration(ytm, d),
                 "remain_year": bond.remain_year(d)})
out = pd.DataFrame(rows)
out.to_csv(folder / "result.csv", index=False)
print(out)
