from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.demo_utils import as_date, bond_from_dict, dump_json, load_json

# 计算久期
# 麦考利久期（默认是macaulay_duration）实际意义是债券的加权平均到期时间
# 修正久期（默认是duration）通过公式来衡量市场收益率变化的时候债券价格的变化。

folder = Path(__file__).parent
data = load_json(folder / "bond_data.json")
bond, d, ytm = bond_from_dict(data), as_date(data["trade_date"]), data["ytm"]
dirty = bond.dirty_price(ytm, d)
macaulay, modified = bond.macaulay_duration(ytm, d), bond.duration(ytm, d)
result = {"macaulay_duration": macaulay, "modified_duration": modified,
          "dirty_price": dirty, "bond_dv01": modified * dirty}
assert modified <= macaulay
dump_json(folder / "result.json", result)
print(result)
