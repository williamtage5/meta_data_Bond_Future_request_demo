from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.demo_utils import as_date, bond_from_dict, dump_json, load_json
try:
    from pybond import TfEvaluator
except ImportError as exc:
    raise SystemExit("请先安装 tea-bond：pip install tea-bond") from exc

folder = Path(__file__).parent
data = load_json(folder / "evaluator_data.json")
bond = bond_from_dict(data)
# TfEvaluator 是 tea-bond 中专门用于“国债现券 + 国债期货期现分析”的评估器。
evaluator = TfEvaluator(data["future_code"], bond, date=as_date(data["trade_date"]),
                        future_price=data["future_price"], bond_ytm=data["bond_ytm"],
                        capital_rate=data["capital_rate"]).calc_all() # .calc_all() 是 TfEvaluator 提供的“计算全部指标”方法。
fields = ["accrued_interest", "deliver_accrued_interest", "cf", "dirty_price", "clean_price",
          "future_dirty_price", "deliver_cost", "basis_spread", "f_b_spread", "carry",
          "net_basis_spread", "duration", "irr", "future_ytm"]
result = {field: getattr(evaluator, field) for field in fields if field != "future_ytm"}
result["future_ytm"] = evaluator.future_ytm()
assert abs(result["net_basis_spread"] - result["basis_spread"] + result["carry"]) < 1e-8
dump_json(folder / "result.json", result)
print(result)
