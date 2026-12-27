import contextlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx

from evals.filings import __main__ as cli
from evals.filings import drafts, edgar, official, remote, report, runner, scoring
from evals.filings.label import make_server
from evals.filings.store import Store, read_jsonl, split_for

GOLD = {
    "period_end": "2026-09-30",
    "revenue_usd_m": 1234.5,
    "eps_gaap": 1.10,
    "eps_adjusted": None,
    "guidance_direction": "raised",
}
DEV = [t for t in edgar.load_universe() if split_for(t) == "dev"][:6]
HOLDOUT = [t for t in edgar.load_universe() if split_for(t) == "holdout"][:2]


def add_case(store, ticker, gold=GOLD, status="ok"):
    store.save_document(
        {
            "id": f"{ticker}-1",
            "ticker": ticker,
            "filed_date": "2026-10-20",
            "accepted_at": "2026-10-20T20:05:00.000Z",
            "url": "https://www.sec.gov/x.htm",
            "text": f"{ticker} synthetic release. Revenue | 1,234.5",
        }
    )
    doc = next(d for d in store.iter_documents() if d["id"] == f"{ticker}-1")
    store.save_label(doc, status, gold, "", "2026-12-01T00:00:00Z")


class FakeClient:
    """Answers with GOLD plus per-ticker changes; an exception instance is raised."""

    def __init__(self, changes=None, tokens=(1000, 100)):
        self.changes, self.tokens, self.calls = changes or {}, tokens, []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        ticker = kwargs["messages"][0]["content"].split()[1]
        change = self.changes.get(ticker, {})
        if isinstance(change, Exception):
            raise change
        stop = change.get("stop", "end_turn")
        body = json.dumps({**GOLD, **change.get("values", {})})
        return SimpleNamespace(
            stop_reason=stop,
            content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=change.get("text", body))],
            model=kwargs["model"],
            _request_id="req_test",
            usage=SimpleNamespace(input_tokens=self.tokens[0], output_tokens=self.tokens[1]),
        )


class EvalCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))

    def run_eval(self, client, split="dev", max_usd=50.0, **kwargs):
        return runner.run(
            self.store, self.store.labeled_cases(split), prompt_name="v1",
            model_spec="claude-opus-5-6@low", split=split, max_usd=max_usd, client=client, **kwargs,
        )


class ScoringTests(EvalCase):
    def test_tolerances(self):
        self.assertTrue(scoring.matches("revenue_usd_m", 57006, 57000))
        self.assertFalse(scoring.matches("revenue_usd_m", 57006, 57.006))
        self.assertTrue(scoring.matches("eps_gaap", 1.10, 1.1))
        self.assertFalse(scoring.matches("eps_gaap", 1.10, 1.11))
        self.assertFalse(scoring.matches("eps_gaap", 0.10, -0.10))
        self.assertTrue(scoring.matches("eps_adjusted", None, None))
        self.assertFalse(scoring.matches("eps_adjusted", None, 0.0))

    def test_outcomes_are_told_apart(self):
        def got(field, value):
            return scoring.outcome(field, GOLD, {**GOLD, field: value})

        self.assertEqual(got("eps_gaap", 1.1), "correct")
        self.assertEqual(got("eps_gaap", 2.0), "wrong")
        self.assertEqual(got("eps_gaap", None), "missed")
        self.assertEqual(got("eps_adjusted", 1.2), "invented")
        self.assertEqual(scoring.outcome("eps_adjusted", GOLD, None), "no_answer")

    def test_statistics(self):
        self.assertAlmostEqual(scoring.sign_test(0, 6), 0.03125)
        self.assertEqual(scoring.sign_test(3, 3), 1.0)
        low, high = scoring.wilson(90, 100)
        self.assertAlmostEqual(low, 0.826, places=3)
        self.assertAlmostEqual(high, 0.945, places=3)


class RunnerTests(EvalCase):
    def test_request_and_log(self):
        add_case(self.store, DEV[0])
        client = FakeClient()
        run_id = self.run_eval(client)
        request = client.calls[0]
        self.assertEqual(request["output_config"]["effort"], "low")
        self.assertEqual(request["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("1.1", request["system"])
        meta = runner.load_meta(self.store, run_id)
        self.assertTrue(meta["complete"])
        self.assertEqual(meta["prompt_text"], runner.load_prompt("v1"))
        row = read_jsonl(self.store.runs / run_id / "results.jsonl")[0]
        self.assertEqual(row["input_accepted_at"], "2026-10-20T20:05:00.000Z")
        self.assertEqual(row["served_model"], "claude-opus-5-6")
        self.assertAlmostEqual(row["cost_usd"], 0.006)

    def test_report_shows_what_improved_and_broke(self):
        for t in DEV:
            add_case(self.store, t)
        first = self.run_eval(FakeClient({DEV[0]: {"values": {"eps_gaap": 9.0}}}))
        second = self.run_eval(FakeClient({DEV[1]: {"values": {"eps_adjusted": 1.2}}}))
        self.assertEqual(runner.previous_run(self.store, second), first)
        self.assertIsNone(runner.previous_run(self.store, first))
        text = report.build(self.store, second, first)
        broke, improved = text.split("### Broke")[1].split("### Improved")
        self.assertIn(f"{DEV[1]}-1 `eps_adjusted`: label None, got 1.2", broke)
        self.assertIn(f"{DEV[0]}-1 `eps_gaap`", improved.split("## All")[0])

    def test_bad_answers_count_but_api_errors_do_not(self):
        for t in DEV[:4]:
            add_case(self.store, t)
        error = anthropic.APIConnectionError(request=httpx.Request("POST", "https://example.test"))
        changes = {DEV[0]: {"stop": "refusal"}, DEV[1]: {"text": "{"}, DEV[2]: error}
        run_id = self.run_eval(FakeClient(changes))
        self.assertFalse(runner.load_meta(self.store, run_id)["complete"])
        text = report.build(self.store, run_id, None)
        self.assertIn("(1/3)", text)
        self.assertIn("refusal 1", text)
        self.assertIn("invalid 1", text)
        self.assertIn("1 API errors", text)

        client = FakeClient()
        self.run_eval(client, resume=run_id)
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(runner.load_meta(self.store, run_id)["complete"])

    def test_spending_never_passes_the_cap(self):
        for t in DEV:
            add_case(self.store, t)
        case = self.store.labeled_cases("dev")[0]
        chars = len(runner.load_prompt("v1")) + len(runner.user_message(case))
        # Every call costs nearly its worst case, and the cap has room for two.
        worst = runner.worst_case("claude-opus-5-6", chars)
        client = FakeClient(tokens=(0, runner.MAX_TOKENS))
        run_id = self.run_eval(client, max_usd=worst * 2.5)
        self.assertEqual(len(client.calls), 2)
        meta = runner.load_meta(self.store, run_id)
        self.assertFalse(meta["complete"])
        self.assertLessEqual(meta["cost_usd"], worst * 2.5)

    def test_long_haiku_prompts_use_the_higher_price(self):
        self.assertAlmostEqual(runner.cost("claude-haiku-5-5", 100_000, 0), 0.01)
        self.assertAlmostEqual(runner.cost("claude-haiku-5-5", 200_000, 0), 0.10)

    def test_holdout_hides_individual_mistakes(self):
        for t in HOLDOUT:
            add_case(self.store, t)
        run_id = self.run_eval(FakeClient({HOLDOUT[0]: {"values": {"eps_gaap": 9.0}}}), split="holdout")
        text = report.build(self.store, run_id, None)
        self.assertIn("(1/2)", text)
        self.assertNotIn(HOLDOUT[0], text)

    def test_eval_without_a_cap_sends_nothing(self):
        add_case(self.store, DEV[0])
        with mock.patch.object(runner, "run") as run, contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["--data", str(self.store.root), "eval", "--prompt", "v1", "--model", "claude-opus-5-6"])
        run.assert_not_called()
        self.assertIn("Nothing was sent", out.getvalue())


class StoreTests(EvalCase):
    def test_unsure_and_changed_documents(self):
        add_case(self.store, DEV[0], status="unsure")
        self.assertEqual(self.store.labeled_cases("dev"), [])
        add_case(self.store, DEV[1])
        doc = next(d for d in self.store.iter_documents() if d["ticker"] == DEV[1])
        self.store.save_document({**doc, "text": "different"})
        with self.assertRaisesRegex(ValueError, "Relabel"):
            self.store.labeled_cases("dev")


class EdgarTests(EvalCase):
    INDEX = """<table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
    <tr><td>1</td><td>8-K</td><td><a href="/ix?doc=/Archives/edgar/data/1/2/a.htm">a.htm</a></td><td>8-K</td></tr>
    <tr><td>2</td><td>PRESS RELEASE</td><td><a href="/Archives/edgar/data/1/2/ex991.htm">ex991.htm</a></td><td>EX-99.1</td></tr>
    <tr><td>3</td><td>SLIDES</td><td><a href="/Archives/edgar/data/1/2/ex992.htm">ex992.htm</a></td><td>EX-99.2</td></tr></table>"""

    def test_table_rows_stay_on_one_line(self):
        text = edgar.html_to_text(
            "<head><title>x</title></head><p>Results<br>Q3</p><table><tr><td>Net loss</td><td>$</td><td>(1.10</td>"
            "<td>)</td></tr><tr><td></td><td> </td></tr><tr><td>Growth</td><td>12</td><td>%</td></tr></table><p>End</p>"
        )
        self.assertEqual(text.split("\n\n"), ["Results\nQ3", "Net loss | $(1.10)\nGrowth | 12%", "End"])

    def test_sec_wrapper_is_removed(self):
        page = "<DOCUMENT>\n<TYPE>EX-99.1\n<FILENAME>x.htm\n<TEXT>\n<HTML><body><p>Results</p></body></HTML>"
        self.assertEqual(edgar.html_to_text(page), "Results")

    def test_layout_table_does_not_merge_the_rows_inside_it(self):
        text = edgar.html_to_text(
            "<table><tr><td><p>Intro</p><table><tr><td>Revenue</td><td>5</td></tr>"
            "<tr><td>EPS</td><td>1</td></tr></table></td></tr></table>"
        )
        self.assertIn("Revenue | 5\nEPS | 1", text)
        self.assertTrue(text.startswith("Intro\n"))

    def test_collects_only_earnings_releases_and_never_excluded_tickers(self):
        recent = {
            "accessionNumber": ["0001-26-3", "0001-26-2", "0001-26-1", "0001-25-9"],
            "form": ["8-K", "8-K", "10-Q", "8-K"],
            "items": ["5.02", "2.02,9.01", "", "2.02"],
            "filingDate": ["2026-11-02", "2026-10-20", "2026-10-21", "2025-10-20"],
            "acceptanceDateTime": ["a", "2026-10-20T20:05:00.000Z", "c", "d"],
        }
        pages = {
            "company_tickers.json": {"0": {"ticker": "MSFT", "cik_str": 1}, "1": {"ticker": "AMZN", "cik_str": 9}},
            "CIK0000000001.json": {"filings": {"recent": recent}},
            "0001-26-2-index.htm": self.INDEX,
            "ex991.htm": "<p>Revenue was $5 million</p>",
        }
        urls = []

        def get(url, timeout):
            urls.append(url)
            page = pages[url.rsplit("/", 1)[1]]
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: page, text=page)

        session = SimpleNamespace(headers={}, get=get)
        client = edgar.Edgar("someone@example.com", session=session, sleep=lambda _: None)
        args = (self.store, ["MSFT", "AMZN"], "2026-07-01", 2, lambda _: None)
        self.assertEqual(client.collect(*args), 1)
        self.assertEqual(client.collect(*args), 0)
        doc = next(self.store.iter_documents())
        self.assertEqual((doc["ticker"], doc["accepted_at"]), ("MSFT", "2026-10-20T20:05:00.000Z"))
        self.assertEqual(doc["text"], "Revenue was $5 million")
        self.assertFalse(any("0000000009" in u for u in urls))


class RemoteTests(EvalCase):
    def test_import_checks_text_and_keeps_newer_labels(self):
        add_case(self.store, DEV[0])
        add_case(self.store, DEV[1])
        docs = {d["ticker"]: d for d in self.store.iter_documents()}

        def row(ticker, saved_at, **data):
            base = {"status": "ok", "values": {**GOLD, "eps_gaap": 2}, "note": "", "saved_at": saved_at}
            return {"id": f"{ticker}-1", "data": {**base, "text_sha256": docs[ticker]["text_sha256"], **data}}

        newer, older = "2026-12-24T00:00:00Z", "2026-11-01T00:00:00Z"
        with contextlib.redirect_stdout(io.StringIO()):
            counts = remote.import_labels(
                self.store, [row(DEV[0], newer), row(DEV[1], older), row(DEV[1], newer, text_sha256="x")]
            )
        self.assertEqual(counts, {"imported": 1, "unchanged": 1, "rejected": 1})
        labels = self.store.labels()
        self.assertEqual(labels[f"{DEV[0]}-1"]["values"]["eps_gaap"], 2)
        self.assertEqual(labels[f"{DEV[1]}-1"]["values"]["eps_gaap"], 1.1)

    def test_page_has_links_but_no_filing_text(self):
        add_case(self.store, DEV[0])
        page = remote.build_page(self.store)
        self.assertIn("https://www.sec.gov/x.htm", page)
        self.assertNotIn("synthetic release", page)
        self.assertNotIn("__DATA__", page)


class OfficialTests(unittest.TestCase):
    def facts(self, **tags):
        def row(start, end, val, filed="2026-08-01"):
            return {"start": start, "end": end, "val": val, "filed": filed}

        gaap = {
            tag: {"units": {"USD/shares" if tag.startswith("Earnings") else "USD": [row(*r) for r in rows]}}
            for tag, rows in tags.items()
        }
        return {"facts": {"us-gaap": gaap}}

    def test_uses_the_quarter_before_the_release_as_first_reported(self):
        facts = self.facts(
            Revenues=[
                ("2026-01-01", "2026-06-30", 14e9),
                ("2025-04-01", "2025-06-30", 6e9),
                ("2026-04-01", "2026-06-30", 7.6e9, "2026-11-01"),
                ("2026-04-01", "2026-06-30", 7.5e9),
            ],
            EarningsPerShareDiluted=[("2026-04-01", "2026-06-30", -0.54)],
        )
        found = official.quarter_facts(facts, "2026-07-24")
        self.assertEqual(found, {"period_end": "2026-06-30", "revenue": [7500.0], "eps": [-0.54]})
        text = "Three Months Ended June 30, 2026\nTotal revenue | $7,500\nEPS | (0.54)"
        self.assertEqual(
            official.pick(found, text), {"period_end": "2026-06-30", "revenue_usd_m": 7500.0, "eps_gaap": -0.54}
        )
        self.assertEqual(
            official.pick(found, "Second quarter"), {"period_end": None, "revenue_usd_m": None, "eps_gaap": None}
        )

    def test_partial_revenue_that_equals_last_years_total_loses_and_is_flagged(self):
        text = "Three Months Ended June 30\nOperating Revenues | $7,534\nOperating Revenues, prior | $6,700"
        facts = self.facts(
            RevenueFromContractWithCustomerIncludingAssessedTax=[("2026-04-01", "2026-06-30", 6.7e9)],
            RegulatedAndUnregulatedOperatingRevenue=[("2026-04-01", "2026-06-30", 7.534e9)],
        )
        self.assertEqual(official.pick(official.quarter_facts(facts, "2026-07-24"), text)["revenue_usd_m"], 7534.0)
        self.assertTrue(official.leads_revenue_row(7534.0, text))
        self.assertFalse(official.leads_revenue_row(6700.0, "Operating Revenues | $7,534 | $6,700"))


class DraftTests(EvalCase):
    def draft(self, quote):
        sources = {name: "release" for name in GOLD}
        return {f"{DEV[0]}-1": {"values": GOLD, "sources": sources, "quotes": {"eps_gaap": [quote]}}}

    def test_quotes_must_be_in_the_filing_and_drafts_are_not_labels(self):
        add_case(self.store, DEV[0])
        doc = next(iter(self.store.iter_documents()))
        good = self.draft(doc["text"][:12])
        drafts.check_drafts(self.store, good)
        with self.assertRaises(ValueError):
            drafts.check_drafts(self.store, self.draft("not in the filing"))
        self.store.labels_path.unlink()
        self.store.drafts_path.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(self.store.labeled_cases("dev"), [])

    def test_import_keeps_where_values_came_from(self):
        add_case(self.store, DEV[0])
        doc = next(iter(self.store.iter_documents()))
        data = {
            "status": "ok", "values": GOLD, "note": "", "saved_at": "2026-12-24T00:00:00Z",
            "text_sha256": doc["text_sha256"], "sources": {"eps_gaap": "sec"}, "guidance_blind": "none",
        }
        remote.import_labels(self.store, [{"id": doc["id"], "data": data}])
        label = self.store.labels()[doc["id"]]
        self.assertEqual((label["sources"], label["guidance_blind"]), ({"eps_gaap": "sec"}, "none"))
        self.assertNotIn("guidance_suggested", label)


    def test_review_covers_disputes_close_calls_and_random_checks_only(self):
        def entry(**close):
            return {"values": GOLD, "sources": {}, "quotes": {}, "why": "", "close": close, "blind": False}

        made = {
            "a": entry(guidance_direction="Hard to say."), "b": entry(), "c": entry(eps_gaap="Rounded."),
            "d": entry(), "e": entry(), "h": entry(revenue_usd_m="Rounded."), "i": entry(),
        }
        splits = {k: "holdout" if k in "hi" else "dev" for k in made}
        answers = {k: dict(GOLD) for k in "abce"} | {"b": {**GOLD, "guidance_direction": "new"}, "d": None}
        pick = lambda n, a=answers: drafts.choose_review(made, splits, a, "Second", {"dev": n, "holdout": n})
        got = pick(0)
        self.assertEqual(
            {k: v["review"] for k, v in got.items()},
            {"a": "close", "b": "disagree", "c": None, "d": "disagree", "e": None, "h": "close", "i": None},
        )
        self.assertEqual(got["b"]["close"], {"guidance_direction": "Second answered new."})
        self.assertEqual(got["c"]["close"], {})
        self.assertEqual(made["c"]["close"], {"eps_gaap": "Rounded."})
        checks = [k for k, v in pick(1).items() if v["review"] == "sample" and v["blind"]]
        self.assertEqual((len(checks), "i" in checks), (2, True))
        with self.assertRaises(ValueError):
            pick(0, answers | {"i": GOLD})
        with self.assertRaises(ValueError):
            pick(0, {k: v for k, v in answers.items() if k != "a"})

    def test_sign_in_is_used_instead_of_a_stored_key(self):
        done = SimpleNamespace(returncode=0, stdout="token\n")
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "old"}), mock.patch.object(runner.subprocess, "run", return_value=done):
            client = runner.make_client()
        self.assertEqual((client.auth_token, client.api_key), ("token", None))
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "key"}), mock.patch.object(runner.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(runner.make_client().api_key, "key")


class LabelServerTests(EvalCase):
    def test_save_validate_and_refuse_other_sites(self):
        add_case(self.store, DEV[0], status="unsure")
        server = make_server(self.store, 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(values, **headers):
            body = json.dumps({"id": f"{DEV[0]}-1", "status": "ok", "values": values, "note": ""}).encode()
            request = urllib.request.Request(
                base + "/api/label", body, {"Content-Type": "application/json", **headers}
            )
            try:
                with urllib.request.urlopen(request) as response:
                    return response.status
            except urllib.error.HTTPError as exc:
                with exc:
                    return exc.code

        self.assertEqual(post({**GOLD, "period_end": "Q3"}), 400)
        self.assertEqual(post(GOLD, Origin="https://evil.example"), 403)
        self.assertEqual(self.store.labels()[f"{DEV[0]}-1"]["status"], "unsure")
        self.assertEqual(post(GOLD), 200)
        self.assertEqual(self.store.labeled_cases("dev")[0]["gold"], GOLD)


if __name__ == "__main__":
    unittest.main()
