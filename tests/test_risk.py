"""Order limits (risk.py): every Trading 212 order passes these checks first."""
import pytest

from seasonality.broker import risk as R


class Acct:
    """A fake Trading 212 account in GBP holding some AAPL, with US stocks priced in USD."""

    def __init__(self, cash=8000.0, total=10000.0, positions=None, orders=None):
        self.cash, self.total = cash, total
        self._positions = positions if positions is not None else [
            {"instrument": {"ticker": "AAPL_US_EQ"}, "quantity": 5, "quantityAvailableForTrading": 5, "currentPrice": 200,
             "walletImpact": {"currency": "GBP", "currentValue": 800.0}}]
        self._orders = orders or []
        self.placed = []

    def summary(self):
        return {"currency": "GBP", "totalValue": self.total, "cash": {"availableToTrade": self.cash}}

    def positions(self):
        return self._positions

    def orders(self):
        return self._orders

    def instruments(self):
        return [{"ticker": t, "currencyCode": "USD"} for t in ("AAPL_US_EQ", "MSFT_US_EQ", "NVDA_US_EQ")] + \
            [{"ticker": "NVD2l_EQ", "currencyCode": "GBX"}]

    def market_order(self, ticker, qty):
        self.placed.append((ticker, qty))
        return {"id": len(self.placed)}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "ORDER_LOG", tmp_path / "log.json")
    monkeypatch.setattr(R, "LIMITS_FILE", tmp_path / "limits.json")
    monkeypatch.setattr(R, "_fx_cache", {("USD", "GBP"): (1e18, 0.8)})  # 1 USD = 0.80 GBP, no network


def test_small_buy_passes_and_is_logged():
    a = Acct()
    order, v = R.place(a, "MSFT_US_EQ", 2, 400.0, "MSFT")  # 800 USD = 640 GBP
    assert a.placed == [("MSFT_US_EQ", 2)] and v["value"] == pytest.approx(640) and v["currency"] == "GBP"
    assert R.status()["today"] == 1


def test_order_over_max_order_is_blocked_in_account_currency():
    R.save_limits({"max_order": 500})
    a = Acct()
    with pytest.raises(R.RiskBlock, match="over your 500 GBP limit"):
        R.place(a, "MSFT_US_EQ", 2, 400.0, "MSFT")
    assert a.placed == []


def test_position_cap_counts_what_you_hold():
    a = Acct()  # AAPL already 800 of 10,000; 25% cap = 2,500
    with pytest.raises(R.RiskBlock, match="AAPL would be 2[0-9.]+% .*25% cap"):
        R.place(a, "AAPL_US_EQ", 11, 200.0, "AAPL")  # +1,760 GBP -> 2,560
    R.place(a, "AAPL_US_EQ", 10, 200.0, "AAPL")      # +1,600 GBP -> 2,400: fine


def test_cash_buffer_and_no_margin():
    a = Acct(cash=1500.0)  # 10% buffer of 10,000 = 1,000 must stay
    with pytest.raises(R.RiskBlock, match="under your 10% buffer"):
        R.place(a, "MSFT_US_EQ", 2, 400.0, "MSFT")  # 640 -> leaves 860
    with pytest.raises(R.RiskBlock, match="only 1,500 GBP cash is free"):
        R.place(a, "NVDA_US_EQ", 20, 200.0, "NVDA")


def test_pending_orders_count_as_filled():
    pending = [{"ticker": "MSFT_US_EQ", "quantity": 5, "limitPrice": 400.0, "status": "NEW"}]  # 1,600 GBP queued
    a = Acct(orders=pending)
    with pytest.raises(R.RiskBlock, match="MSFT would be"):
        R.place(a, "MSFT_US_EQ", 3, 400.0, "MSFT")  # 1,600 + 960 = 2,560 > 2,500


def test_one_buy_per_stock_per_day_and_blocklist():
    a = Acct()
    R.place(a, "MSFT_US_EQ", 1, 400.0, "MSFT")
    with pytest.raises(R.RiskBlock, match="already bought MSFT today"):
        R.place(a, "MSFT_US_EQ", 1, 400.0, "MSFT")
    R.save_limits({"one_buy_per_day": False, "blocked": "nvda, tsla"})
    R.place(a, "MSFT_US_EQ", 1, 400.0, "MSFT")
    with pytest.raises(R.RiskBlock, match="never-buy list"):
        R.place(a, "NVDA_US_EQ", 1, 200.0, "NVDA")


def test_daily_limit_applies_to_buys_never_to_sells():
    R.save_limits({"max_orders_per_day": 1})
    a = Acct()
    R.place(a, "MSFT_US_EQ", 1, 400.0, "MSFT")
    with pytest.raises(R.RiskBlock, match="1 buys already today"):
        R.place(a, "NVDA_US_EQ", 1, 200.0, "NVDA")
    R.place(a, "AAPL_US_EQ", -5, 0.0, "AAPL")  # getting out is always allowed
    assert a.placed[-1] == ("AAPL_US_EQ", -5)


def test_no_short_selling():
    a = Acct()
    with pytest.raises(R.RiskBlock, match="short selling is off"):
        R.place(a, "AAPL_US_EQ", -6, 0.0, "AAPL")


def test_batch_is_checked_as_if_earlier_orders_filled():
    a = Acct(cash=3000.0)  # buffer 1,000: 2,000 spendable in total
    batch = []
    R.place(a, "MSFT_US_EQ", 2, 600.0, "MSFT", batch=batch)  # 960
    batch.append({"ticker": "MSFT_US_EQ", "value": 960.0})
    with pytest.raises(R.RiskBlock, match="buffer"):
        R.place(a, "NVDA_US_EQ", 7, 200.0, "NVDA", batch=batch)  # 1,120 more -> 920 left < 1,000


def test_gbx_prices_are_pence():
    a = Acct()
    _, v = R.place(a, "NVD2l_EQ", 10, 1500.0, "NVDL")  # 10 x 1,500p = 150 GBP
    assert v["value"] == pytest.approx(150)


def test_limits_validation():
    with pytest.raises(ValueError):
        R.save_limits({"max_position_pct": 150})
    with pytest.raises(ValueError):
        R.save_limits({"max_order": "lots"})
    assert R.save_limits({"max_order": "0"})["max_order"] == 0  # 0 = no limit
