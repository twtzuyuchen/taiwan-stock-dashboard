"""chip_tracking 離線測試：合成資料，不連網、不耗 FinMind 額度。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pandas as pd

from chip_tracking import compute_chip_tracking, estimate_margin_cost


def _price_df(days=70, start=100.0, step=0.0):
    dates = pd.bdate_range("2026-09-01", periods=days).strftime("%Y-%m-%d")
    closes = [start + step * i for i in range(days)]
    return pd.DataFrame({
        "date": dates, "close": closes,
        "Trading_Volume": [1_000_000] * days,
    })


def _margin_df(price_df, balance=10000, buy=100, short=3000):
    return pd.DataFrame({
        "date": price_df["date"],
        "MarginPurchaseTodayBalance": [balance] * len(price_df),
        "MarginPurchaseBuy": [buy] * len(price_df),
        "ShortSaleTodayBalance": [short] * len(price_df),
    })


class TestMarginCost(unittest.TestCase):
    def test_seed_and_weighted_average(self):
        price = pd.DataFrame({"date": ["2026-12-29", "2026-12-30"],
                              "close": [100.0, 110.0]})
        margin = pd.DataFrame({
            "date": ["2026-12-29", "2026-12-30"],
            "MarginPurchaseTodayBalance": [1000, 1000],
            "MarginPurchaseBuy": [0, 100],
        })
        balance, cost, date = estimate_margin_cost(margin, price)
        self.assertEqual(balance, 1000)
        # 種子 100；次日 (100*900 + 110*100)/1000 = 101
        self.assertAlmostEqual(cost, 101.0)
        self.assertEqual(date, "2026-12-30")


class TestComputeChipTracking(unittest.TestCase):
    def test_maintenance_and_alerts(self):
        # 股價由 100 跌到約 65，融資成本種子在高檔 -> 維持率應跌破 130 警示
        price = _price_df(days=70, start=100.0, step=-0.5)
        margin = _margin_df(price, balance=10000, buy=0, short=100)
        result = compute_chip_tracking("5425", price, margin, pd.DataFrame(),
                                       pd.DataFrame(), pd.DataFrame(), {})
        self.assertTrue(result["available"])
        self.assertLess(result["maintenance_ratio_pct"], 130)
        self.assertTrue(any(a["level"] == "red" for a in result["alerts"]))
        self.assertEqual(result["ma_pattern"], "空頭排列(5<20<60)")

    def test_etf_financing_ratio(self):
        price = _price_df(days=70, start=90.0)
        margin = _margin_df(price, balance=50000, buy=0, short=600)
        result = compute_chip_tracking("0050", price, margin, pd.DataFrame(),
                                       pd.DataFrame(), pd.DataFrame(), {})
        # 成本種子 90、收盤 90、成數 90% -> 90/(90*0.9)*100 = 111.1
        self.assertAlmostEqual(result["maintenance_ratio_pct"], 111.1, places=1)
        self.assertEqual(result["financing_ratio"], 0.9)

    def test_institutional_nets_and_trust_cost(self):
        price = _price_df(days=70, start=50.0)
        margin = _margin_df(price)
        last_date = price["date"].iloc[-1]
        inst = pd.DataFrame({
            "date": [last_date] * 3,
            "name": ["Foreign_Investor", "Investment_Trust", "Dealer_self"],
            "buy": [2_000_000, 500_000, 0],
            "sell": [1_000_000, 0, 100_000],
        })
        result = compute_chip_tracking("2301", price, margin, inst,
                                       pd.DataFrame(), pd.DataFrame(), {})
        self.assertEqual(result["foreign_net_lots"], 1000)
        self.assertEqual(result["trust_net_lots"], 500)
        self.assertEqual(result["dealer_net_lots"], -100)
        self.assertEqual(result["inst_net_lots"], 1400)
        # 投信買超日收盤 50 -> 投信成本 50、乖離 0
        self.assertAlmostEqual(result["trust_cost"], 50.0)
        self.assertAlmostEqual(result["trust_cost_deviation_pct"], 0.0)

    def test_sbl_columns_defensive(self):
        price = _price_df(days=70, start=50.0)
        margin = _margin_df(price)
        sbl = pd.DataFrame({
            "date": [price["date"].iloc[-2], price["date"].iloc[-1]],
            "SBLShortSalesPreviousDayBalance": [12000, 11000],
            "SBLShortSalesShortSales": [300, 200],
            "SBLShortSalesCurrentDayBalance": [11000, 10000],
        })
        result = compute_chip_tracking("2301", price, margin, pd.DataFrame(),
                                       pd.DataFrame(), sbl, {})
        self.assertEqual(result["sbl_balance_lots"], 10000)
        self.assertEqual(result["sbl_daily_lots"], 200)

    def test_missing_price_unavailable(self):
        result = compute_chip_tracking("9999", pd.DataFrame(), pd.DataFrame(),
                                       pd.DataFrame(), pd.DataFrame(),
                                       pd.DataFrame(), {})
        self.assertFalse(result["available"])


if __name__ == "__main__":
    unittest.main()
