import tempfile
import unittest
from pathlib import Path

from tradingagents.execution.broker.alpaca import AlpacaBroker
from tradingagents.execution.kill_switch import KillSwitch, TradingStopped
from tradingagents.execution.schemas import OrderRequest


class FakeSession:
    def __init__(self):
        self.headers, self.bodies = {}, []

    def request(self, method, url, *, timeout, json):
        self.bodies.append(json)
        return self

    def raise_for_status(self):
        pass

    def json(self):
        return {}


class OrderRequestTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.switch = KillSwitch(Path(folder.name) / "STOP")

    def test_alpaca_sends_nothing_while_stopped(self):
        session = FakeSession()
        broker = AlpacaBroker("test-key", "test-secret", session=session, kill_switch=self.switch)
        self.switch.stop("test")
        for side in ("buy", "sell"):
            with self.assertRaises(TradingStopped):
                broker.submit_order(OrderRequest("SPY", side, qty=1))
        self.assertEqual(session.bodies, [])
        self.switch.resume()
        broker.submit_order(OrderRequest("SPY", "buy", qty=1))
        self.assertEqual(len(session.bodies), 1)

    def test_needs_exactly_one_size(self):
        with self.assertRaises(ValueError):
            OrderRequest("SPY", "buy")
        with self.assertRaises(ValueError):
            OrderRequest("SPY", "buy", 100.0, qty=1)

    def test_alpaca_sends_dollars_or_shares(self):
        session = FakeSession()
        broker = AlpacaBroker("test-key", "test-secret", session=session, kill_switch=self.switch)
        broker.submit_order(OrderRequest("SPY", "buy", notional_usd=100.0))
        broker.submit_order(OrderRequest("SPY", "sell", qty=1.5, client_order_id="a"))

        common = {"symbol": "SPY", "type": "market", "time_in_force": "day"}
        self.assertEqual(session.bodies[0], {**common, "side": "buy", "notional": 100.0})
        self.assertEqual(session.bodies[1], {**common, "side": "sell", "qty": "1.5", "client_order_id": "a"})


if __name__ == "__main__":
    unittest.main()
