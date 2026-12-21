# V14(무매4) 골든 스냅샷 생성기 — Spring Boot 이식본(trading-bot)이 같은 입력에서 같은 결과를 내는지 비교하는 기준.
#
#   python tests/golden/gen_v14_golden.py            # tests/golden/v14_golden.json 생성
#
# 실제 봇 코드(V14Strategy.get_plan, ConfigManager의 장부·예산·졸업 계산, get_budget_allocation)를 그대로 호출한다.
# 입력은 고정 시드 난수 + 경계 사례. get_plan은 설정 조회만 가짜(FakeCfg)로 바꿔 끼워 입력을 직접 정한다.
import datetime
import json
import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from config import ConfigManager  # noqa: E402
from strategy_v14 import V14Strategy  # noqa: E402

rng = random.Random(14)
TICKERS = ["SOXL", "TQQQ"]


# ---------------------------------------------------------------- 1. 일일 주문표 (get_plan, 정규장)

class FakeCfg:
    """get_plan이 읽는 설정만 흉내 낸다. set_reverse_state 호출은 기록해 둔다."""

    def __init__(self, seed, split, target, reverse, other_locked, v14_state):
        self.seed, self.split, self.target = seed, split, target
        self.reverse, self.other_locked, self.v14_state = reverse, other_locked, v14_state
        self.reverse_set = None

    def check_lock(self, ticker, market_type): return False
    def get_total_locked_cash(self, exclude_ticker=None): return self.other_locked
    def get_split_count(self, t): return self.split
    def get_target_profit(self, t): return self.target
    def get_seed(self, t): return self.seed
    def get_reverse_state(self, t): return dict(self.reverse)
    def calculate_v14_state(self, t): return self.v14_state
    def get_absolute_t_val(self, t, q, a): return ConfigManager.get_absolute_t_val(self, t, q, a)

    def set_reverse_state(self, ticker, is_active, day_count, exit_target=0.0, last_update_date=None):
        self.reverse_set = {"is_active": is_active, "day_count": day_count, "exit_target": exit_target}


def plan_case(ticker, price, avg, qty, prev_close, ma5, cash, seed, split, target, reverse, other_locked, v14_state):
    cfg = FakeCfg(seed, split, target, reverse, other_locked, v14_state)
    out = V14Strategy(cfg).get_plan(ticker, price, avg, qty, prev_close, ma_5day=ma5, market_type="REG",
                                    available_cash=cash, is_simulation=False, is_snapshot_mode=True)
    keep = ["core_orders", "bonus_orders", "total_q", "avg_price", "t_val", "one_portion", "process_status",
            "is_reverse", "star_price", "star_ratio", "real_cash_used"]
    return {
        "input": {"ticker": ticker, "current_price": price, "avg_price": avg, "qty": qty, "prev_close": prev_close,
                  "ma_5day": ma5, "available_cash": cash, "seed": seed, "split": split, "target": target,
                  "reverse": reverse, "other_locked": other_locked,
                  "v14_state": {"t_val": v14_state[0], "budget": v14_state[1], "rem_cash": v14_state[2]}},
        "expected": {**{k: out.get(k) for k in keep}, "reverse_set": cfg.reverse_set},
    }


plans = []
NO_REV = {"is_active": False, "day_count": 0, "exit_target": 0.0}
# 경계 사례
plans += [
    plan_case("SOXL", 30.0, 0.0, 0, 29.5, 0.0, 5000.0, 6720.0, 40.0, 12.0, NO_REV, 0.0, (0.0, 168.0, 6720.0)),   # 새출발
    plan_case("SOXL", 0.0, 25.0, 100, 0.0, 0.0, 5000.0, 6720.0, 40.0, 12.0, NO_REV, 0.0, (10.0, 168.0, 4000.0)),  # 가격 오류
    plan_case("TQQQ", 0.0, 50.0, 40, 49.0, 50.0, 3000.0, 6720.0, 40.0, 10.0, NO_REV, 0.0, (12.0, 170.0, 4000.0)),  # 현재가 0 → 전일 종가
    plan_case("TQQQ", 60.0, 50.0, 40, 59.0, 55.0, 3000.0, 6720.0, 40.0, 10.0, NO_REV, 0.0, (12.0, 170.0, 4000.0)), # 목표가 돌파
]
for _ in range(600):
    ticker = rng.choice(TICKERS)
    seed = rng.choice([6720.0, 10000.0, round(rng.uniform(2000, 40000), 2)])
    split = rng.choice([20.0, 30.0, 40.0, 40.0])
    target = rng.choice([10.0, 12.0, 15.0, round(rng.uniform(5, 20), 1)])
    portion = seed / split
    avg = round(rng.uniform(5, 120), rng.choice([2, 4]))
    t_target = rng.choice([0.0, rng.uniform(0, split * 0.5), rng.uniform(split * 0.5, split - 1),
                           rng.uniform(split - 1, split), rng.uniform(split, split * 1.2)])
    qty = int(t_target * portion / avg) if t_target > 0 else rng.choice([0, 1, 2, 3])
    if qty == 0:
        avg = rng.choice([0.0, avg])
    price = round(avg * rng.uniform(0.7, 1.3), 2) if avg > 0 else round(rng.uniform(5, 120), 2)
    prev_close = rng.choice([0.0, round(price * rng.uniform(0.95, 1.05), 2), round(price * rng.uniform(0.95, 1.05), 2)])
    ma5 = rng.choice([0.0, round(price * rng.uniform(0.9, 1.1), 4)])
    rem_cash = round(rng.uniform(0, seed), 2)
    ledger_t = round(rng.uniform(0, split * 1.1), 4)
    budget = rng.choice([portion, rem_cash / max(1.0, split - ledger_t), round(rng.uniform(0, portion * 2), 2)])
    cash = rng.choice([0.0, round(rng.uniform(0, portion * 2), 2), round(rng.uniform(0, seed * 2), 2)])
    other_locked = rng.choice([0.0, 0.0, round(rng.uniform(0, cash), 2)])
    if rng.random() < 0.3:
        reverse = {"is_active": True, "day_count": rng.choice([1, 1, 2, 3, 5, 9]), "exit_target": rng.choice([0.0, -15.0, -20.0])}
    else:
        reverse = NO_REV
    plans.append(plan_case(ticker, price, avg, qty, prev_close, ma5, cash, seed, split, target, reverse,
                           other_locked, (ledger_t, budget, rem_cash)))


# ---------------------------------------------------------------- 2~4. 장부 계산·졸업 (ConfigManager 실물)

def random_records(start, n, price0):
    """현실적인 사이클 장부: 매수 위주, 가끔 부분 매도·전량 매도, 리버스 구간."""
    recs, held, d, rid, rev = [], 0, start, 0, False
    for _ in range(n):
        d += datetime.timedelta(days=rng.randint(1, 3))
        rid += 1
        if rng.random() < 0.08:
            rev = not rev
        price = round(price0 * rng.uniform(0.6, 1.4), rng.choice([2, 4]))
        if held > 0 and rng.random() < 0.25:
            qty = held if rng.random() < 0.15 else rng.randint(1, held)
            side = "SELL"
            held -= qty
        else:
            qty = rng.randint(1, 30)
            side = "BUY"
            held += qty
        recs.append({"id": rid, "date": d.isoformat(), "ticker": "SOXL", "side": side, "price": price, "qty": qty,
                     "avg_price": rng.choice([0.0, round(price * rng.uniform(0.9, 1.1), 4)]),
                     "exec_id": f"X{rid}", "is_reverse": rev})
    return recs


def with_cm(fn):
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            os.makedirs("data", exist_ok=True)
            return fn(ConfigManager())
        finally:
            os.chdir(old)


def ledger_case(_):
    seed = rng.choice([6720.0, round(rng.uniform(2000, 30000), 2)])
    split = rng.choice([20.0, 40.0])
    fee = rng.choice([0.0, 0.25, 0.07])
    recs = random_records(datetime.date(2026, 1, 5), rng.randint(0, 25), rng.uniform(10, 80))
    qty, avg = rng.randint(0, 300), round(rng.uniform(5, 100), 2)

    def run(cm):
        cm.set_seed("SOXL", seed)
        cm._save_json(cm.FILES["SPLIT"], {"SOXL": split})
        cm.set_fee("SOXL", fee)
        cm._save_json(cm.FILES["LEDGER"], recs)
        t, budget, rem = cm.calculate_v14_state("SOXL")
        hq, havg, inv, sold = cm.calculate_holdings("SOXL")
        abs_t, portion = cm.get_absolute_t_val("SOXL", qty, avg)
        return {"v14_state": {"t_val": t, "budget": budget, "rem_cash": rem},
                "holdings": {"qty": hq, "avg_price": havg, "invested": inv, "sold": sold},
                "escrow": cm.get_escrow_cash("SOXL"),
                "absolute_t": {"t_val": abs_t, "portion": portion}}

    return {"input": {"seed": seed, "split": split, "fee": fee, "records": recs, "qty": qty, "avg": avg},
            "expected": with_cm(run)}


def graduation_case(_):
    seed = round(rng.uniform(2000, 30000), 2)
    split = rng.choice([20.0, 40.0])
    fee = rng.choice([0.0, 0.25])
    target = rng.choice([10.0, 12.0])
    compound = rng.choice([0.0, 50.0, 70.0, 100.0])
    reverse = rng.random() < 0.3
    prev_close = rng.choice([0.0, round(rng.uniform(10, 80), 2)])
    recs = random_records(datetime.date(2026, 3, 2), rng.randint(1, 20), rng.uniform(10, 80))

    def run(cm):
        cm.set_seed("SOXL", seed)
        cm._save_json(cm.FILES["SPLIT"], {"SOXL": split})
        cm._save_json(cm.FILES["PROFIT_CFG"], {"SOXL": target})
        cm.set_fee("SOXL", fee)
        cm.set_compound_rate("SOXL", compound)
        cm._save_json(cm.FILES["LEDGER"], recs)
        if reverse:
            cm.set_reverse_state("SOXL", True, 3, -20.0)
        hist, added = cm.archive_graduation("SOXL", "2026-12-18", prev_close)
        grad = [{k: r[k] for k in ("side", "price", "qty")} for r in hist["trades"][len(recs):]]
        return {"grad_records": grad, "profit": hist["profit"], "yield": hist["yield"],
                "invested": hist["invested"], "revenue": hist["revenue"], "added_seed": added,
                "new_seed": cm.get_seed("SOXL")}

    return {"input": {"seed": seed, "split": split, "fee": fee, "target": target, "compound": compound,
                      "reverse": reverse, "prev_close": prev_close, "records": recs},
            "expected": with_cm(run)}


# ---------------------------------------------------------------- 4-1. 일일 장부 동기화·졸업 (TelegramSyncEngine.process_auto_sync 실물)

def sync_cases(count):
    """실제 process_auto_sync(V14 경로)를 가짜 증권사·고정 시계(2026-12-21 04:00 ET, 월)로 돌린다.
    대상 거래일은 직전 거래일 2026-12-18."""
    import asyncio
    import types
    sys.modules.setdefault("yfinance", types.ModuleType("yfinance"))
    tg = types.ModuleType("telegram")
    tg.InlineKeyboardButton = tg.InlineKeyboardMarkup = lambda *a, **k: None
    sys.modules.setdefault("telegram", tg)
    import pytz
    import telegram_sync_engine as tse

    fixed = pytz.timezone("US/Eastern").localize(datetime.datetime(2026, 12, 21, 4, 0, 0))

    class FixedDT(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

    tse.datetime = types.SimpleNamespace(datetime=FixedDT, timedelta=datetime.timedelta, date=datetime.date)

    class Bot:
        async def send_message(self, *a, **k): return None
        async def send_photo(self, *a, **k): return None
        async def send_animation(self, *a, **k): return None

    class Broker:
        def __init__(self, qty, avg, execs, price, prev):
            self.qty, self.avg, self.execs, self.price, self.prev = qty, avg, execs, price, prev
        def get_recent_stock_split(self, t, last): return 0.0, ""
        def get_account_balance(self): return 10000.0, {"SOXL": {"qty": self.qty, "avg": self.avg}}
        def get_execution_history(self, t, a, b): return [dict(e) for e in self.execs]
        def get_current_price(self, t): return self.price
        def get_previous_close(self, t): return self.prev

    class View:
        def create_profit_image(self, **k): return None

    out = []
    for i in range(count):
        seed, split, fee = round(rng.uniform(3000, 20000), 2), rng.choice([20.0, 40.0]), rng.choice([0.0, 0.25])
        target, compound = rng.choice([10.0, 12.0]), rng.choice([0.0, 70.0])
        reverse = rng.random() < 0.25
        recs = random_records(datetime.date(2026, 11, 2), rng.randint(0, 12), rng.uniform(10, 60))
        recs = [r for r in recs if r["date"] < "2026-12-18"]
        if recs and rng.random() < 0.2:   # 같은 날 이미 한 번 동기화된 기록
            recs.append({**recs[-1], "id": recs[-1]["id"] + 1, "date": "2026-12-18", "exec_id": "X_SAME"})
        held = max(0, sum(r["qty"] if r["side"] == "BUY" else -r["qty"] for r in recs))
        execs = []
        for k in range(rng.choice([0, 0, 1, 2, 3])):
            side = rng.choice(["01", "02", "02"])
            execs.append({"sll_buy_dvsn_cd": side, "ft_ccld_qty": str(rng.randint(1, 20)),
                          "ft_ccld_unpr3": str(round(rng.uniform(10, 60), rng.choice([2, 4]))),
                          "ord_tmd": f"{rng.randint(93000, 155959):06d}"})
        mode = rng.choice(["match", "avg_only", "gap", "gap", "zero", "zero_with_sells"])
        net = sum(int(e["ft_ccld_qty"]) * (1 if e["sll_buy_dvsn_cd"] == "02" else -1) for e in execs)
        if mode == "zero_with_sells":
            execs = [{"sll_buy_dvsn_cd": "01", "ft_ccld_qty": str(max(1, held)),
                      "ft_ccld_unpr3": str(round(rng.uniform(10, 60), 4)), "ord_tmd": "155900"}]
        if mode == "match":
            qty = max(0, held + net)
        elif mode == "avg_only":
            qty = held
            execs = []
        elif mode in ("zero", "zero_with_sells"):
            qty = 0
        else:
            qty = max(0, held + net + rng.choice([-5, -1, 1, 3, 10]))
        avg = 0.0 if qty == 0 else round(rng.uniform(10, 60), 4)
        price = rng.choice([0.0, round(rng.uniform(10, 60), 2)])
        prev = rng.choice([0.0, round(rng.uniform(10, 60), 2)])

        def run(cm):
            cm.set_seed("SOXL", seed)
            cm._save_json(cm.FILES["SPLIT"], {"SOXL": split})
            cm._save_json(cm.FILES["PROFIT_CFG"], {"SOXL": target})
            cm._save_json(cm.FILES["TICKER"], ["SOXL"])
            cm.set_fee("SOXL", fee)
            cm.set_compound_rate("SOXL", compound)
            cm._save_json(cm.FILES["LEDGER"], recs)
            if reverse:
                cm.set_reverse_state("SOXL", True, 2, -20.0)
            async def go():
                eng = tse.TelegramSyncEngine(cm, Broker(qty, avg, execs, price, prev), None, None, View(),
                                             asyncio.Lock(), {})
                return await eng.process_auto_sync("SOXL", 1, types.SimpleNamespace(bot=Bot()), silent_ledger=True)

            res = asyncio.run(go())
            ledger = [{k: r.get(k) for k in ("date", "side", "qty", "price", "avg_price", "is_reverse")}
                      for r in cm.get_ledger() if r["ticker"] == "SOXL"]
            hist = cm.get_history()
            return {"result": res, "records": ledger, "seed": cm.get_seed("SOXL"),
                    "reverse_active": cm.get_reverse_state("SOXL").get("is_active", False),
                    "graduation": ({k: hist[-1][k] for k in ("profit", "yield", "invested", "revenue")} if hist else None)}

        out.append({"input": {"seed": seed, "split": split, "fee": fee, "target": target, "compound": compound,
                              "reverse": reverse, "records": recs, "actual_qty": qty, "actual_avg": avg,
                              "execs": execs, "current_price": price, "prev_close": prev, "mode": mode},
                    "expected": with_cm(run)})
    return out


# ---------------------------------------------------------------- 4-2. 리버스 회복 탈출 판정 (config.reverse_exit_check)

def reverse_exit_cases(count):
    from config import reverse_exit_check
    out = []
    for i in range(count):
        exit_target = rng.choice([0.0, -12.0, -10.0, -20.0, -15.0])
        target = rng.choice([10.0, 12.0, 8.5])
        avg = rng.choice([0.0, round(rng.uniform(10, 60), 4)])
        price = rng.choice([0.0, round(avg * rng.uniform(0.7, 1.1), 2) if avg else round(rng.uniform(10, 60), 2)])
        if i % 7 == 0 and avg > 0:   # 경계값: 정확히 기준
            price = round(avg * (1 - target / 100.0), 2)
        ok, ret, level = reverse_exit_check(exit_target, target, price, avg)
        out.append({"input": {"exit_target": exit_target, "target": target, "price": price, "avg": avg},
                    "expected": {"exit": ok, "ret": ret, "level": level}})
    return out


# ---------------------------------------------------------------- 5. 계좌 현금 나누기 (get_budget_allocation)

class AllocCfg:
    def __init__(self, info): self.info = info
    def get_reverse_state(self, t): return {"is_active": self.info[t]["reverse"]}
    def get_order_locked(self, t): return False
    def get_escrow_cash(self, t): return self.info[t]["escrow"]
    def get_split_count(self, t): return self.info[t]["split"]
    def get_seed(self, t): return self.info[t]["seed"]


def allocation_case(_):
    from scheduler_core import get_budget_allocation
    pool = ["SOXL", "TQQQ", "TECL", "UPRO"]
    tickers = rng.sample(pool, rng.randint(1, 4))
    info = {t: {"reverse": rng.random() < 0.3, "escrow": round(rng.uniform(0, 3000), 2),
                "split": rng.choice([20.0, 40.0]), "seed": round(rng.uniform(2000, 20000), 2)} for t in tickers}
    cash = rng.choice([0.0, round(rng.uniform(0, 30000), 2)])
    order, alloc = get_budget_allocation(cash, tickers, AllocCfg(info))
    return {"input": {"cash": cash, "tickers": tickers, "info": info},
            "expected": {"order": order, "allocated": alloc}}


if __name__ == "__main__":
    golden = {
        "generated_by": "tests/golden/gen_v14_golden.py",
        "plans": plans,
        "ledgers": [ledger_case(i) for i in range(150)],
        "graduations": [graduation_case(i) for i in range(80)],
        "allocations": [allocation_case(i) for i in range(120)],
        "syncs": sync_cases(150),
        "reverse_exits": reverse_exit_cases(200),
    }
    with open(os.path.join(HERE, "v14_golden.json"), "w", encoding="utf-8") as f:
        json.dump(golden, f, ensure_ascii=False, indent=1)
    print(f"plans={len(plans)} ledgers={len(golden['ledgers'])} graduations={len(golden['graduations'])} "
          f"allocations={len(golden['allocations'])} syncs={len(golden['syncs'])} reverse_exits={len(golden['reverse_exits'])}")
