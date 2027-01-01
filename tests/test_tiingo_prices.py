import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage
from langgraph.prebuilt import ToolNode

from llm_trading.landing import land
from tradingagents.agents.utils.core_stock_tools import get_stock_data
from tradingagents.agents.utils.technical_indicators_tools import get_indicators
from tradingagents.dataflows import tiingo
from tradingagents.dataflows.config import get_config, set_config
from tradingagents.dataflows.tiingo import PriceDataError
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.trading_graph import _price_tool_error

SPLIT_DAY = date(2024, 6, 10)


def weekdays(start, end):
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def bar(day):
    after = day >= SPLIT_DAY
    close = 100.0 if after else 1000.0
    return {
        "date": day.isoformat(), "open": close, "high": close + 1, "low": close - 1, "close": close,
        "volume": 5000 if after else 500, "divCash": 0.0, "splitFactor": 10.0 if day == SPLIT_DAY else 1.0,
    }


class TiingoPricesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        bars = [bar(d) for d in weekdays(date(2024, 1, 2), date(2024, 6, 28))]
        land(Path(folder.name), "NVDA", bars, datetime(2024, 6, 29, tzinfo=UTC), "r")
        self.addCleanup(set_config, get_config())
        set_config({
            "price_data_dir": Path(folder.name), "tool_vendors": {},
            "data_vendors": dict(DEFAULT_CONFIG["data_vendors"]),
        })
        # Any use of Yahoo that a test does not expect is a failure.
        for name in ("tradingagents.dataflows.stockstats_utils.yf", "tradingagents.dataflows.y_finance.yf"):
            mock = patch(name).start()
            mock.Ticker.side_effect = mock.download.side_effect = AssertionError("called Yahoo")
        self.addCleanup(patch.stopall)
        self.node = ToolNode([get_stock_data, get_indicators], handle_tool_errors=_price_tool_error)

    def call(self, tool, trade_date, **args):
        message = AIMessage("", tool_calls=[{"name": tool, "args": args, "id": "1"}])
        state = {"messages": [message], "trade_date": trade_date}
        return self.node.invoke(state)["messages"][0].content

    def prices(self, trade_date, start, end, symbol="NVDA"):
        return self.call("get_stock_data", trade_date, symbol=symbol, start_date=start, end_date=end)

    def test_defaults_use_the_store(self):
        vendors = DEFAULT_CONFIG["data_vendors"]
        self.assertEqual((vendors["core_stock_apis"], vendors["technical_indicators"]), ("tiingo", "tiingo"))

    def test_a_later_split_is_invisible(self):
        text = self.prices("2024-06-07", "2024-06-03", "2024-06-07")
        self.assertIn("2024-06-07,1000.0,1001.0,999.0,1000.0,500\n", text)
        self.assertNotIn("split,", text)

    def test_a_known_split_adjusts_earlier_bars_and_is_listed(self):
        text = self.prices("2024-06-10", "2024-06-07", "2024-06-10")
        self.assertIn("2024-06-07,100.0,100.1,99.9,100.0,5000\n", text)
        self.assertIn("# 2024-06-10: split, 10 new shares per old share", text)

    def test_the_model_cannot_ask_past_the_trade_date(self):
        text = self.prices("2024-06-07", "2024-06-03", "2024-06-28")
        self.assertNotIn("2024-06-10", text)
        self.assertIn(",1000.0,500\n", text)
        text = self.call("get_indicators", "2024-06-07", symbol="NVDA", indicator="close_10_ema",
                         curr_date="2024-06-28", look_back_days=5)
        self.assertNotIn("2024-06-10", text)
        self.assertIn("2024-06-07: 1000.0", text)

    def test_the_trade_date_is_hidden_from_the_model(self):
        for tool in (get_stock_data, get_indicators):
            self.assertNotIn("trade_date", tool.tool_call_schema.model_json_schema()["properties"])

    def test_an_earlier_window_uses_the_same_price_basis(self):
        text = self.prices("2024-06-12", "2024-05-01", "2024-05-03")
        self.assertIn("2024-05-03,100.0,", text)

    def test_indicators_are_not_distorted_by_a_split(self):
        text = self.call("get_indicators", "2024-06-12", symbol="NVDA", indicator="close_50_sma",
                         curr_date="2024-06-12", look_back_days=1)
        self.assertIn("2024-06-12: 100.0", text)

    def test_an_unknown_indicator_is_reported_to_the_model(self):
        text = self.call("get_indicators", "2024-06-12", symbol="NVDA", indicator="nope",
                         curr_date="2024-06-12")
        self.assertIn("not supported", text)

    def test_a_failed_indicator_never_switches_to_yahoo(self):
        with patch("stockstats.wrap", side_effect=RuntimeError("broken")):
            with self.assertRaisesRegex(RuntimeError, "broken"):
                tiingo.get_indicator("NVDA", "rsi", "2024-06-12", 5)

    def test_a_past_date_without_stored_prices_ends_the_run(self):
        for symbol in ("AMD", "CNC.TO"):
            with self.assertRaisesRegex(PriceDataError, "not in the local price store"):
                self.prices("2024-06-07", "2024-06-03", "2024-06-07", symbol=symbol)
        with self.assertRaisesRegex(PriceDataError, "as early as"):
            self.prices("2023-06-07", "2023-06-03", "2023-06-07")

    def test_stale_prices_end_the_run(self):
        self.assertIn("Newest bar available: 2024-06-28", self.prices("2024-07-02", "2024-06-24", "2024-07-02"))
        with self.assertRaisesRegex(PriceDataError, "newest stored NVDA bar"):
            self.prices("2024-07-03", "2024-06-24", "2024-07-03")

    def test_yahoo_covers_missing_tickers_on_current_dates_only(self):
        with patch.object(tiingo, "_today", return_value=date(2024, 6, 11)), \
                patch.object(tiingo, "get_YFin_data_online", return_value="bars") as yahoo:
            text = self.prices("2024-06-07", "2024-06-03", "2024-06-07", symbol="AMD")
            self.assertTrue(text.startswith("# Source: Yahoo Finance"))
            yahoo.assert_called_once_with("AMD", "2024-06-03", "2024-06-07")
            with self.assertRaises(PriceDataError):
                self.prices("2024-06-06", "2024-06-03", "2024-06-06", symbol="AMD")


if __name__ == "__main__":
    unittest.main()
