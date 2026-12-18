# VR5 Pool 사용한도(주기 단위) / 당일 매수 예산 / 원장 소급 동기화 회귀 테스트
import datetime
import os
import sys
import types

import pytz
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy_vr import VRStrategy
from config import ConfigManager
import scheduler_trade


def rec(date, side, qty, price):
    return {"date": date, "side": side, "qty": qty, "price": price}


# ---------------------------------------------------------------- 1. 주기 단위 상한

def test_previous_cycle_churn_does_not_block_new_cycle():
    """구버전 버그: 평생 누적 매수가 상한을 넘으면 Pool이 가득 차 있어도 매수가 영구 중단됐다."""
    vr = VRStrategy()
    cfg = {"deposit": 0.0, "cycle_start_date": "2026-12-14", "cycle_start_pool": 10000.0}
    records = [
        rec("2026-11-20", "BUY", 100, 25.0), rec("2026-11-25", "SELL", 100, 25.0),
        rec("2026-12-01", "BUY", 100, 25.0), rec("2026-12-05", "SELL", 100, 25.0),
    ]  # 이전 주기 누적 매수 $5,000 (구버전 기준 50% 상한 도달)
    b = vr.calc_cycle_buy_budget(cfg, records, pool_current=10000.0)
    assert b["cycle_used"] == 0
    assert b["cap_amt"] == 5000.0
    assert b["budget"] == 5000.0


def test_cycle_usage_is_net_and_capped():
    vr = VRStrategy()
    cfg = {"deposit": 100.0, "cycle_start_date": "2026-12-14", "cycle_start_pool": 8000.0}
    records = [
        rec("2026-12-10", "BUY", 1000, 10.0),   # 이전 주기 — 무시
        rec("2026-12-15", "BUY", 300, 10.0),    # 주기 내 매수 $3,000
        rec("2026-12-16", "SELL", 50, 20.0),    # 주기 내 매도 $1,000 → 순사용 $2,000
    ]
    b = vr.calc_cycle_buy_budget(cfg, records, pool_current=6000.0)
    assert b["cap_ratio"] == 0.75
    assert b["cap_amt"] == 6000.0
    assert b["cycle_used"] == 2000.0
    assert b["remaining_cap"] == 4000.0
    assert b["budget"] == 4000.0


def test_cycle_cap_exhausted_gives_zero_budget():
    vr = VRStrategy()
    cfg = {"deposit": 0.0, "cycle_start_date": "2026-12-14", "cycle_start_pool": 10000.0}
    records = [rec("2026-12-15", "BUY", 600, 10.0)]  # $6,000 > 50% 한도 $5,000
    b = vr.calc_cycle_buy_budget(cfg, records, pool_current=4000.0)
    assert b["remaining_cap"] == 0
    assert b["budget"] == 0


def test_cycle_start_pool_reconstructed_when_missing():
    """필드 도입 이전 설정: last_v_update를 주기 시작일로, 현재 Pool + 주기 순매수를 시작 Pool로 역산."""
    vr = VRStrategy()
    cfg = {"deposit": 0.0, "last_v_update": "2026-12-14"}
    records = [rec("2026-12-15", "BUY", 100, 20.0)]  # $2,000
    b = vr.calc_cycle_buy_budget(cfg, records, pool_current=8000.0)
    assert b["cycle_start_date"] == "2026-12-14"
    assert b["cycle_start_pool"] == 10000.0
    assert b["remaining_cap"] == 3000.0


def test_budget_limited_by_cash_and_pool():
    vr = VRStrategy()
    cfg = {"deposit": 0.0, "cycle_start_date": "2026-12-14", "cycle_start_pool": 10000.0}
    assert vr.calc_cycle_buy_budget(cfg, [], pool_current=10000.0, cash=1200.0)["budget"] == 1200.0
    assert vr.calc_cycle_buy_budget(cfg, [], pool_current=900.0)["budget"] == 900.0


# ---------------------------------------------------------------- 2. 사다리 예산 절단

LADDER_CFG = {"enabled": True, "v_value": 10000.0, "band_pct": 15}


def _buys(ladder):
    return [o for o in ladder["orders"] if o["side"] == "BUY"]


def test_ladder_unlimited_when_budget_none():
    vr = VRStrategy()
    ladder = vr.get_ladder_orders("TQQQ", 80.0, 100, LADDER_CFG)
    assert len(_buys(ladder)) > 3
    assert not ladder["buy_truncated"] and not ladder["buy_cap_reached"]


def test_ladder_buy_total_never_exceeds_budget_and_keeps_highest_prices():
    vr = VRStrategy()
    # 현재가 $100(E=V) / ±20% 범위 → 매수($85~)·매도($115~) 사다리 모두 범위 안
    full = _buys(vr.get_ladder_orders("TQQQ", 100.0, 100, LADDER_CFG, range_pct=20))
    budget = 500.0
    ladder = vr.get_ladder_orders("TQQQ", 100.0, 100, LADDER_CFG, range_pct=20, buy_budget=budget)
    buys = _buys(ladder)
    total = sum(o["qty"] * o["price"] for o in buys)
    assert 0 < total <= budget
    assert ladder["buy_truncated"]
    # 가장 먼저 체결될 높은 가격 칸부터 남아야 한다
    assert [o["price"] for o in buys] == [o["price"] for o in full[:len(buys)]]
    # 매도 사다리는 예산과 무관하게 유지
    assert len([o for o in ladder["orders"] if o["side"] == "SELL"]) > 0


def test_ladder_partial_lot_when_budget_between_rungs():
    vr = VRStrategy()
    cfg = {"enabled": True, "v_value": 100000.0, "band_pct": 15}
    full = _buys(vr.get_ladder_orders("TQQQ", 80.0, 1000, cfg))
    assert full[0]["qty"] > 1
    budget = full[0]["price"] * full[0]["qty"] + full[1]["price"] * 1.5
    buys = _buys(vr.get_ladder_orders("TQQQ", 80.0, 1000, cfg, buy_budget=budget))
    assert len(buys) == 2
    assert buys[1]["qty"] == 1


def test_ladder_zero_budget_sells_only():
    vr = VRStrategy()
    ladder = vr.get_ladder_orders("TQQQ", 100.0, 100, LADDER_CFG, range_pct=20, buy_budget=0.0)
    assert _buys(ladder) == []
    assert ladder["buy_cap_reached"]
    assert len([o for o in ladder["orders"] if o["side"] == "SELL"]) > 0


# ---------------------------------------------------------------- 3. 원장 동기화

def kis_exec(side_cd, qty, price):
    return {"sll_buy_dvsn_cd": side_cd, "ft_ccld_qty": str(qty), "ft_ccld_unpr3": str(price)}


class FakeBroker:
    def __init__(self, fail_dates=()):
        self.fail_dates = set(fail_dates)
        self.calls = []

    def get_execution_history(self, ticker, start, end, strict=False):
        assert strict, "VR 원장 동기화는 strict 조회를 써야 한다"
        self.calls.append(start)
        if start in self.fail_dates:
            return None
        return [kis_exec("02", 1, 10.0)]  # 매일 1주 매수 체결


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return ConfigManager()


@pytest.fixture
def frozen_now(monkeypatch):
    """2026-12-30(수) 04:03 ET 실행으로 고정 — 직전 완료 거래일은 12-29."""
    est = pytz.timezone("US/Eastern")

    class FixedDT(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return est.localize(datetime.datetime(2026, 12, 30, 4, 3))

    shim = types.SimpleNamespace(datetime=FixedDT, timedelta=datetime.timedelta, date=datetime.date)
    monkeypatch.setattr(scheduler_trade, "datetime", shim)


def _seed_last_synced(cfg, date_str):
    cfg.sync_vr_ledger("TQQQ", date_str, [])


def test_sync_ledger_skips_already_synced_or_older_dates(cfg):
    assert cfg.sync_vr_ledger("TQQQ", "2026-12-22", [kis_exec("02", 1, 10.0)]) == 1
    assert cfg.sync_vr_ledger("TQQQ", "2026-12-22", [kis_exec("02", 1, 10.0)]) == 0
    assert cfg.sync_vr_ledger("TQQQ", "2026-12-21", [kis_exec("02", 1, 10.0)]) == 0
    assert len(cfg.get_vr_ledger("TQQQ")["records"]) == 1


def test_backfill_syncs_every_missed_session(cfg, frozen_now):
    _seed_last_synced(cfg, "2026-12-22")
    broker = FakeBroker()
    ok, synced, failed = scheduler_trade._sync_vr_ledger_backfill(cfg, broker, "TQQQ")
    assert ok and failed is None
    # 12-25(성탄절) 휴장, 주말 제외
    assert synced == ["2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29"]
    led = cfg.get_vr_ledger("TQQQ")
    assert led["last_synced"] == "2026-12-29"
    assert len(led["records"]) == 4


def test_backfill_stops_on_api_failure_and_retries_later(cfg, frozen_now):
    _seed_last_synced(cfg, "2026-12-22")
    ok, synced, failed = scheduler_trade._sync_vr_ledger_backfill(cfg, FakeBroker(fail_dates={"20261224"}), "TQQQ")
    assert not ok
    assert synced == ["2026-12-23"]
    assert failed == "2026-12-24"
    assert cfg.get_vr_ledger("TQQQ")["last_synced"] == "2026-12-23"  # 실패일은 완료 처리되지 않음

    ok, synced, _ = scheduler_trade._sync_vr_ledger_backfill(cfg, FakeBroker(), "TQQQ")
    assert ok
    assert synced == ["2026-12-24", "2026-12-28", "2026-12-29"]
    assert len(cfg.get_vr_ledger("TQQQ")["records"]) == 4


def test_backfill_first_run_syncs_only_last_session(cfg, frozen_now):
    broker = FakeBroker()
    ok, synced, _ = scheduler_trade._sync_vr_ledger_backfill(cfg, broker, "TQQQ")
    assert ok and synced == ["2026-12-29"]


def test_backfill_noop_when_up_to_date(cfg, frozen_now):
    _seed_last_synced(cfg, "2026-12-29")
    broker = FakeBroker()
    ok, synced, _ = scheduler_trade._sync_vr_ledger_backfill(cfg, broker, "TQQQ")
    assert ok and synced == [] and broker.calls == []


# ---------------------------------------------------------------- 4. 타전략(V14) 현금 몫 보호

def test_vr_cash_excludes_v14_remaining_seed(cfg):
    cfg.set_active_tickers(["SOXL"])
    cfg.set_seed("SOXL", 5000.0)
    cfg.set_vr_config("TQQQ", {**cfg.get_vr_config("TQQQ"), "enabled": True})
    vr_cash, reserved = cfg.get_vr_available_cash(12000.0)
    assert reserved == 5000.0  # SOXL 장부 없음 → 잔여 시드 = 시드 전액
    assert vr_cash == 7000.0


def test_vr_ticker_not_reserved_even_if_active(cfg):
    cfg.set_active_tickers(["SOXL", "TQQQ"])
    cfg.set_seed("SOXL", 5000.0)
    cfg.set_seed("TQQQ", 9999.0)
    cfg.set_vr_config("TQQQ", {**cfg.get_vr_config("TQQQ"), "enabled": True})
    _, reserved = cfg.get_vr_available_cash(20000.0)
    assert reserved == 5000.0


def test_vr_cash_zero_when_account_short(cfg):
    cfg.set_active_tickers(["SOXL"])
    cfg.set_seed("SOXL", 5000.0)
    cfg.set_vr_config("TQQQ", {**cfg.get_vr_config("TQQQ"), "enabled": True})
    assert cfg.get_vr_available_cash(4000.0) == (0.0, 5000.0)
