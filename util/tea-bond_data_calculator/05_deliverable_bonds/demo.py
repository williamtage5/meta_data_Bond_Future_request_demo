from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.demo_utils import as_date, dump_json, load_json
try:
    from pybond import Future
except ImportError as exc:
    raise SystemExit("请先安装 tea-bond：pip install tea-bond") from exc

# 判断一只或多只国债，是否满足某个国债期货合约的可交割券条件。

folder = Path(__file__).parent
fdata, bonds = load_json(folder / "future_data.json"), load_json(folder / "bonds_data.json")
future, delivery = Future(fdata["future_code"]), as_date(fdata["delivery_date"])
rows = []
for item in bonds:
    carry, maturity = as_date(item["carry_date"]), as_date(item["maturity_date"])
    rows.append({"bond_code": item["bond_code"], "remain_year": (maturity - delivery).days / 365.0,
                 "is_deliverable": future.is_deliverable(carry, maturity, delivery)}) # 这里给整个的可供考虑的现券列表都打上是否可交割的标签
dump_json(folder / "result.json", rows)
print(rows)
