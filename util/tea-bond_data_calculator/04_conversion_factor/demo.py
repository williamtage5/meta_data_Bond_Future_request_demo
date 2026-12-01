from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.demo_utils import bond_from_dict, dump_json, load_json
try:
    from pybond import Future
except ImportError as exc:
    raise SystemExit("请先安装 tea-bond：pip install tea-bond") from exc

# 转换因子：是衡量债券与期货之间关系的指标。期货是1，债券是N。在计算的时候国债是用的除以CF，期货数字计算的时候是用的乘以CF。

folder = Path(__file__).parent
data = load_json(folder / "future_data.json")
bond, future = bond_from_dict(data), Future(data["future_code"])
result = {"future_code": data["future_code"], "conversion_factor": bond.cf(future),
          "deliver_date": future.deliver_date()}
assert result["conversion_factor"] > 0
dump_json(folder / "result.json", result)
print(result)
