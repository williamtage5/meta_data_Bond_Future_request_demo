from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.demo_utils import as_date, bond_from_dict, dump_json, load_json

folder = Path(__file__).parent
data = load_json(folder / "bond_data.json")
bond, d, ytm = bond_from_dict(data), as_date(data["trade_date"]), data["ytm"]
dirty = bond.dirty_price(ytm, d)
clean = bond.clean_price(ytm, d)
accrued = bond.accrued_interest(d)
recovered = bond.calc_ytm_with_clean_price(clean, d) #反推验证计算正确性
result = {"dirty_price": dirty, "accrued_interest": accrued, "clean_price": clean,
          "recovered_ytm": recovered, "price_error": bond.clean_price(recovered, d) - clean}
assert abs(dirty - clean - accrued) < 1e-8
dump_json(folder / "result.json", result)
print(result)
