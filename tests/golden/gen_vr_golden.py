# VR5 골든 스냅샷 생성기 — Spring Boot 이식본(trading-bot)이 같은 입력에서 같은 결과를 내는지 비교하는 기준.
#
#   python tests/golden/gen_vr_golden.py            # tests/golden/vr_golden.json, nyse_sessions.json 생성
#
# 실제 봇 코드(VRStrategy, ConfigManager)를 그대로 호출해서 결과를 기록한다. 입력은 고정 시드 난수 + 경계 사례.
# 필요 패키지: pytz, pandas_market_calendars (봇 requirements와 같음)
import datetime
import json
import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from strategy_vr import VRStrategy  # noqa: E402

vr = VRStrategy()
rng = random.Random(20261221)


# ---------------------------------------------------------------- 1. 사다리

def ladder_case(price, qty, v, band, range_pct=15.0, max_orders=20, budget=None, enabled=True):
    cfg = {"enabled": enabled, "v_value": v, "band_pct": band}
    out = vr.get_ladder_orders("TQQQ", price, qty, cfg, range_pct=range_pct,
                               max_orders_per_side=max_orders, buy_budget=budget)
    return {
        "input": {"price": price, "qty": qty, "v": v, "band_pct": band, "range_pct": range_pct,
                  "max_orders": max_orders, "budget": budget, "enabled": enabled},
        "expected": {
            "orders": out["orders"], "lot_size": out["lot_size"], "low": out["low"], "high": out["high"],
            "range_low": out["range_low"], "range_high": out["range_high"], "portfolio": out["portfolio"],
            "buy_amount": out["buy_amount"], "buy_truncated": out["buy_truncated"],
            "buy_cap_reached": out["buy_cap_reached"],
        },
    }


ladders = [
    # 비활성 / 입력 누락
    ladder_case(80.0, 100, 10000.0, 15, enabled=False),
    ladder_case(80.0, 100, 0.0, 15),
    ladder_case(0.0, 100, 10000.0, 15),
    ladder_case(80.0, 0, 10000.0, 15),
    # 기존 pytest와 같은 사례
    ladder_case(80.0, 100, 10000.0, 15),
    ladder_case(100.0, 100, 10000.0, 15, range_pct=20),
    ladder_case(100.0, 100, 10000.0, 15, range_pct=20, budget=500.0),
    ladder_case(100.0, 100, 10000.0, 15, range_pct=20, budget=0.0),
    ladder_case(80.0, 1000, 100000.0, 15),
    # 하한·상한을 크게 벗어난 캐치업 상태
    ladder_case(50.0, 100, 10000.0, 15),
    ladder_case(150.0, 100, 10000.0, 15),
    # 소수 밴드, 1주 보유, 아주 큰 계좌
    ladder_case(63.37, 1, 70.0, 12.5),
    ladder_case(25.5, 40000, 1000000.0, 15),
]
for _ in range(400):
    price = round(rng.uniform(5, 300), 2)
    qty = rng.choice([1, 2, 5, 10, 37, 100, 250, 999, 3000, 12000])
    e = price * qty
    v = round(e * rng.uniform(0.6, 1.5), 2)
    band = rng.choice([10, 12.5, 15, 15, 15, 20])
    range_pct = rng.choice([15.0, 15.0, 10.0, 20.0])
    max_orders = rng.choice([20, 20, 10, 5])
    budget = rng.choice([None, None, 0.0, round(rng.uniform(0, e * 0.3), 2), round(rng.uniform(0, 5000), 2)])
    ladders.append(ladder_case(price, qty, v, band, range_pct, max_orders, budget))


# ---------------------------------------------------------------- 2. 주기 매수 예산

def budget_case(cfg, records, pool_current, cash):
    out = vr.calc_cycle_buy_budget(cfg, records, pool_current, cash=cash)
    return {"input": {"cfg": cfg, "records": records, "pool_current": pool_current, "cash": cash}, "expected": out}


budgets = []
for _ in range(200):
    start = datetime.date(2026, 12, 14)
    cfg = {"deposit": rng.choice([0.0, 0.0, 100.0, 500.0])}
    if rng.random() < 0.7:
        cfg["cycle_start_date"] = start.isoformat()
        if rng.random() < 0.8:
            cfg["cycle_start_pool"] = round(rng.uniform(0, 20000), 2)
    else:
        cfg["last_v_update"] = start.isoformat()
    records = []
    for _ in range(rng.randint(0, 12)):
        d = start + datetime.timedelta(days=rng.randint(-10, 10))
        records.append({"date": d.isoformat(), "side": rng.choice(["BUY", "BUY", "SELL"]),
                        "qty": rng.randint(1, 200), "price": round(rng.uniform(5, 120), 4)})
    records.sort(key=lambda r: r["date"])
    pool = round(rng.uniform(-500, 20000), 2)
    cash = rng.choice([None, round(rng.uniform(0, 15000), 2)])
    budgets.append(budget_case(cfg, records, pool, cash))


# ---------------------------------------------------------------- 3. 다음 V

next_vs = []
for _ in range(200):
    cfg = {"v_value": round(rng.uniform(0, 200000), 2), "pool": round(rng.uniform(-1000, 50000), 2),
           "g_factor": rng.choice([0, 1, 5, 10, 10, 11, 12, 20])}
    e = rng.choice([None, round(rng.uniform(0, 250000), 2)])
    deposit = rng.choice([0.0, 250.0, 500.0, round(rng.uniform(-3000, 3000), 2)])
    next_vs.append({"input": {"cfg": cfg, "current_value": e, "deposit": deposit},
                    "expected": vr.calc_next_v(cfg, current_value=e, deposit=deposit)})


# ---------------------------------------------------------------- 4. 달력월 더하기 (G 갱신 주기)

add_months = []
for _ in range(200):
    d = datetime.date(2024, 1, 1) + datetime.timedelta(days=rng.randint(0, 1500))
    m = rng.choice([1, 2, 6, 6, 12, 13])
    add_months.append({"date": d.isoformat(), "months": m, "expected": VRStrategy._add_months(d, m).isoformat()})
for d in ["2024-01-31", "2024-08-31", "2025-08-29", "2023-08-31", "2027-12-31"]:
    add_months.append({"date": d, "months": 6, "expected": VRStrategy._add_months(datetime.date.fromisoformat(d), 6).isoformat()})


# ---------------------------------------------------------------- 5. Pool 잔액 역산 + 원장 반영 (ConfigManager 실물)

def pool_cases():
    from config import ConfigManager
    cases = []
    old = os.getcwd()
    for i in range(60):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                cm = ConfigManager()
                cfg = {**cm.get_vr_config("TQQQ"), "enabled": True,
                       "pool_initial": round(rng.uniform(0, 30000), 2),
                       "invested_deposits": rng.choice([0.0, 500.0, round(rng.uniform(0, 5000), 2)]),
                       "dividends": rng.choice([0.0, 0.0, round(rng.uniform(0, 300), 2)])}
                cm.set_vr_config("TQQQ", cfg)
                days = []
                d = datetime.date(2026, 11, 2)
                for _ in range(rng.randint(0, 8)):
                    d += datetime.timedelta(days=rng.randint(1, 3))
                    execs = [{"sll_buy_dvsn_cd": rng.choice(["01", "02", "02"]),
                              "ft_ccld_qty": str(rng.randint(0, 50)),
                              "ft_ccld_unpr3": str(round(rng.uniform(5, 120), rng.choice([2, 4, 6])))}
                             for _ in range(rng.randint(0, 4))]
                    cm.sync_vr_ledger("TQQQ", d.isoformat(), execs)
                    days.append({"date": d.isoformat(), "execs": execs})
                pool, total_buy, total_sell, net = cm.get_vr_pool_state("TQQQ")
                cases.append({
                    "input": {"pool_initial": cfg["pool_initial"], "invested_deposits": cfg["invested_deposits"],
                              "dividends": cfg["dividends"], "days": days},
                    "expected": {"records": cm.get_vr_ledger("TQQQ")["records"], "pool": pool,
                                 "total_buy": total_buy, "total_sell": total_sell, "net_trade": net},
                })
            finally:
                os.chdir(old)
    return cases


# ---------------------------------------------------------------- 6. NYSE 거래일

def nyse_sessions():
    import pandas_market_calendars as mcal
    nyse = mcal.get_calendar("NYSE")
    return [d.strftime("%Y-%m-%d") for d in nyse.schedule(start_date="2020-01-01", end_date="2030-12-31").index]


if __name__ == "__main__":
    golden = {
        "generated_by": "tests/golden/gen_vr_golden.py",
        "ladders": ladders,
        "cycle_budgets": budgets,
        "next_v": next_vs,
        "add_months": add_months,
        "pool_state": pool_cases(),
    }
    with open(os.path.join(HERE, "vr_golden.json"), "w", encoding="utf-8") as f:
        json.dump(golden, f, ensure_ascii=False, indent=1)
    with open(os.path.join(HERE, "nyse_sessions.json"), "w", encoding="utf-8") as f:
        json.dump(nyse_sessions(), f)
    print(f"ladders={len(ladders)} budgets={len(budgets)} next_v={len(next_vs)} add_months={len(add_months)}")
