import re
import unittest
from types import SimpleNamespace

from tradingagents.agents.managers.portfolio_manager import create_portfolio_manager
from tradingagents.execution.signal_parser import SignalParser


class FakeLLM:
    def __init__(self, content: str):
        self.content = content
        self.prompt = None

    def invoke(self, prompt):
        self.prompt = prompt
        return SimpleNamespace(content=self.content)


class FakeMemory:
    def get_memories(self, situation, n_matches):
        return []


def run_portfolio_manager(reply: str):
    llm = FakeLLM(reply)
    debate_keys = (
        "history",
        "aggressive_history",
        "conservative_history",
        "neutral_history",
        "current_aggressive_response",
        "current_conservative_response",
        "current_neutral_response",
    )
    state = {
        "company_of_interest": "NVDA",
        "risk_debate_state": {**{key: "" for key in debate_keys}, "count": 0},
        "market_report": "",
        "news_report": "",
        "fundamentals_report": "",
        "sentiment_report": "",
        "investment_plan": "",
        "trader_investment_plan": "",
    }
    return llm, create_portfolio_manager(llm, FakeMemory())(state)


class PortfolioManagerPromptTests(unittest.TestCase):
    def test_prompt_asks_for_confidence_right_after_rating(self):
        llm, _ = run_portfolio_manager("")

        structure = llm.prompt.split("**Required Output Structure:**")[1].split("---")[0]
        sections = re.findall(r"^\d+\. \*\*(.+?)\*\*:", structure, re.MULTILINE)

        self.assertEqual(sections, ["Rating", "Confidence", "Executive Summary", "Investment Thesis"])
        self.assertIn("One decimal number from 0 to 1", structure)

    def test_parser_reads_a_decision_in_the_requested_format(self):
        # The same structure in the markdown styles models commonly reply with.
        for reply in (
            "1. **Rating**: Buy\n2. **Confidence**: 0.72\n3. **Executive Summary**: Enter slowly.",
            "## 1. Rating: **Buy**\n\n## 2. Confidence: **0.72**\n\n## 3. Executive Summary\nEnter slowly.",
            "### Rating\n**Buy**\n\n### Confidence\n**0.72**\n\n### Executive Summary\nEnter slowly.",
        ):
            with self.subTest(reply=reply):
                _, result = run_portfolio_manager(reply)
                intent = SignalParser().parse(symbol="NVDA", raw_decision=result["final_trade_decision"])

                self.assertEqual(intent.action, "buy")
                self.assertEqual(intent.confidence, 0.72)


if __name__ == "__main__":
    unittest.main()
