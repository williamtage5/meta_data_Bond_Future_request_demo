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
bond_data, ctd_data = data["bond"], data["ctd"]
bond, ctd_bond = bond_from_dict(bond_data), bond_from_dict(ctd_data)
evaluator = TfEvaluator(data["future_code"], bond, date=as_date(data["trade_date"]),
                        future_price=data["future_price"], bond_ytm=bond_data["ytm"],
                        capital_rate=data["capital_rate"]).calc_all()
result = {"bond_dv01": evaluator.dv01(),
          "future_dv01": evaluator.future_dv01(ctd_bond, ctd_data["ytm"]),
          "neutral_cf": evaluator.neutral_cf(ctd_bond, ctd_data["ytm"]),
          "neutral_net_basis_spread": evaluator.neutral_net_basis_spread(ctd_bond, ctd_data["ytm"])}
dump_json(folder / "result.json", result)
print(result)
