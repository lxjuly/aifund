import json
import unittest
from pathlib import Path

from tradingagents.execution.signal_parser import SignalParser


FIXTURES = Path(__file__).parent / "harness_fixtures" / "signal_parser_cases.json"


class SignalParserHarnessTests(unittest.TestCase):
    def setUp(self):
        self.parser = SignalParser()
        self.cases = json.loads(FIXTURES.read_text(encoding="utf-8"))

    def test_signal_parser_golden_cases(self):
        for case in self.cases:
            with self.subTest(case=case["name"]):
                intent = self.parser.parse(
                    symbol=case["symbol"],
                    raw_decision=case["raw_decision"],
                )
                self.assertEqual(intent.rating, case["expected_rating"])
                self.assertEqual(intent.action, case["expected_action"])
                self.assertEqual(intent.confidence, case["expected_confidence"])
                self.assertTrue(intent.thesis_excerpt)

    def test_signal_parser_rejects_unknown_decision_shape(self):
        with self.assertRaises(ValueError):
            self.parser.parse(
                symbol="NVDA",
                raw_decision="Executive Summary: interesting setup but no explicit rating is provided.",
            )

    def test_signal_parser_refuses_to_guess(self):
        for raw_decision in (
            "Buy or sell? The evidence is unclear.",
            "Do not buy more here.",
            "**Rating**: Buy / Overweight / Hold / Underweight / Sell",
            "**Rating**: Buy or Hold",
            "**Rating**: Buy\n\nOn reflection:\n\n**Rating**: Sell",
        ):
            with self.subTest(raw_decision=raw_decision):
                with self.assertRaises(ValueError):
                    self.parser.parse(symbol="NVDA", raw_decision=raw_decision)

    def test_confidence_is_read_only_from_its_label(self):
        unreadable = (
            "Confidence: high\n\n1. Enter slowly",
            "We have high confidence. 1. Enter now",
            "Confidence:\n\n1. Enter slowly",
            "### Confidence\n\n1. Enter slowly",
            "Confidence:\n\n1.\nEnter slowly",
            "Confidence: 1. Enter slowly",
            "Confidence: high (0.9)",
            "Confidence: 1 of 5",
            "Confidence: 1/5",
            "Confidence: 1 to 10",
            "Confidence: 70",
            "Confidence:\n\n90% of analysts agree",
            "Confidence:",
            "Our confidence grew after 1 strong quarter.",
            "The bull analyst's confidence: 0.9",
            # The first label decides, so a later number cannot replace it.
            "Confidence: high\n\nConfidence: 0.9",
        )
        for text in unreadable:
            with self.subTest(text=text):
                intent = self.parser.parse(symbol="NVDA", raw_decision=f"**Rating**: Buy\n\n{text}")
                self.assertIsNone(intent.confidence)

    def test_confidence_formats_that_are_read(self):
        for text, expected in (
            ("2. **Confidence**: 0.72", 0.72),
            ("## 2. Confidence: **0.72**", 0.72),
            ("**Confidence:** 0.72", 0.72),
            ("### Confidence\n\n**0.72**", 0.72),
            ("| Confidence | 0.72 |", 0.72),
            ("Confidence (0 to 1): 0.72", 0.72),
            ("Confidence level: 72%", 0.72),
            ("Confidence: 0.72 (the analysts disagree)", 0.72),
            ("Confidence: 0.72. The analysts disagree.", 0.72),
            ("Confidence: 0.72.", 0.72),
            ("Confidence: 1", 1.0),
            ("Confidence: 0", 0.0),
        ):
            with self.subTest(text=text):
                intent = self.parser.parse(symbol="NVDA", raw_decision=f"**Rating**: Buy\n\n{text}")
                self.assertEqual(intent.confidence, expected)

        same_line = self.parser.parse(symbol="NVDA", raw_decision="**Rating**: Buy | **Confidence**: 0.72")
        self.assertEqual(same_line.confidence, 0.72)


if __name__ == "__main__":
    unittest.main()
