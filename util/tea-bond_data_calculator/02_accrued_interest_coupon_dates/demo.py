from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.demo_utils import as_date, bond_from_dict, dump_json, load_json

folder = Path(__file__).parent
data = load_json(folder / "bond_data.json")
bond = bond_from_dict(data)
d, until = as_date(data["trade_date"]), as_date(data["until_date"]) # until_date是人为指定的最后的查询日期，通常并不想要查看到债券到期时间，而只是想计算某个持有区间的指标计算情况
previous, next_date = bond.nearest_cp_date(d)
result = {"accrued_interest": bond.accrued_interest(d), "previous_coupon_date": previous, # accrued_interest应计利息，previous_coupon_date上一付息日
          "next_coupon_date": next_date, # next_coupon_date下一付息日
          "coupon_per_period": bond.coupon_rate * bond.par_value / bond.inst_freq, # 单期票息，每个付息周期支付多少利息
          "remain_coupon_count": bond.remain_cp_num(d, None), # remain_coupon_count剩余付息次数
          "coupon_dates_until": bond.remain_cp_dates_until(d, until, None)} # 查询从计算日 d 开始，到截止日 until 为止，这只债券未来有哪些付息日。引入util date只用来计算了这个指标，其他的指标计算并不需要这个数据输入
assert next_date > d
dump_json(folder / "result.json", result)
print(result)
