"""The evaluation as a page of Markdown."""

import numpy as np

from .evaluate import Evaluation, beaten

ROWS = [
    ("Return per year", "annual_return", "{:.1%}"),
    ("Volatility", "volatility", "{:.1%}"),
    ("Sharpe", "sharpe", "{:.2f}"),
    ("Sortino", "sortino", "{:.2f}"),
    ("Worst fall", "max_drawdown", "{:.1%}"),
    ("Turnover per year", "turnover", "{:.1f}x"),
    ("Trading costs", "costs", "${:,.0f}"),
    ("Invested on average", "invested", "{:.0%}"),
]


def render(e: Evaluation, *, holdout: bool, earlier_runs: int) -> str:
    """`earlier_runs` counts the evaluations saved before this one."""
    name, settings = e.strategy.name, e.result.settings
    benchmark = list(e.runs)[-1]
    names = list(e.runs)
    last = e.result.equity.index[-1]
    low, high = e.ranges["sharpe"]
    below, above = e.ranges["difference"]
    verdict = (
        "better than" if below > 0 else "worse than" if above < 0 else "not clearly different from"
    )
    lines = [
        f"# {name}",
        "",
        f"{e.first_decision} to {last}, {settings.schedule} decisions, {settings.slippage_bps:g} bps slippage, "
        f"`{settings.risk.name}` limits, ${settings.cash:,.0f} at the start.",
        "",
        *(["**Holdout run.** This period can be looked at once per strategy.", ""] if holdout else []),
        *_table(["", *names], [[label, *(form.format(e.metrics[n][key]) for n in names)] for label, key, form in ROWS]),
        "",
        "## How sure is this?",
        "",
        f"- **Sharpe:** {e.metrics[name]['sharpe']:.2f}, with a 95% range of {low:.2f} to {high:.2f}.",
        f"- **Against {benchmark}:** {verdict} {benchmark}. The difference in Sharpe is between "
        f"{below:+.2f} and {above:+.2f}.",
    ]
    if e.random:
        spread = np.percentile(e.random, [5, 95])
        lines.append(
            f"- **Against luck:** before costs it beat {beaten(e):.0%} of {len(e.random)} portfolios that held "
            f"{e.strategy.hold} symbols picked at random. Those earned {np.mean(e.random):.1%} a year on average, "
            f"mostly between {spread[0]:.1%} and {spread[1]:.1%}."
        )
    lines += [
        f"- **Earlier tries on record:** {earlier_runs}. The best of many tries "
        "looks good by luck.",
        "",
        "## By year",
        "",
        *_table(["", *names], [
            [_year(year, e.first_decision, last), *(f"{v:.1%}" for v in row)]
            for year, row in zip(e.years.index, e.years.to_numpy())
        ]),
        "",
        "## By trading cost",
        "",
        "Return per year at each level of slippage per side.",
        "",
        *_table(["", *names], [
            [f"{bps:g} bps", *(f"{v:.1%}" for v in row)]
            for bps, row in zip(e.slippage.index, e.slippage.to_numpy())
        ]),
    ]
    if e.rank_correlation:
        lines += [
            "",
            "## Does the score predict returns?",
            "",
            "Rank correlation between the scores and the returns that followed: 1 is perfect, 0 is none. "
            "An average within two standard errors of 0 is not evidence.",
            "",
            *_table(["Days ahead", "Average", "Standard error", "Decisions"], [
                [str(h), f"{c['mean']:+.3f}", f"{c['error']:.3f}", str(c["days"])]
                for h, c in e.rank_correlation.items()
            ]),
            "",
            "Average return over the next 21 days, by score:",
            "",
            *_table(["Score", "Return"], [[group, f"{value:.2%}"] for group, value in e.groups.items()]),
        ]
    lines += [
        "",
        "## Limits",
        "",
        "- Cash earns nothing, and Sharpe is measured against a zero rate.",
        "- The slippage is an assumption until paper fills exist.",
        f"- The price history was fetched on {e.data_retrieved_at:%Y-%m-%d} and is assumed to have been known "
        "on each day.",
    ]
    return "\n".join(lines) + "\n"


def _year(year, first, last) -> str:
    if year == first.year and (first.month, first.day) > (1, 7):
        return f"{year} (from {first:%b %-d})"
    if year == last.year and (last.month, last.day) < (12, 24):
        return f"{year} (to {last:%b %-d})"
    return str(year)


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|---" * len(header) + "|",
        *("| " + " | ".join(row) + " |" for row in rows),
    ]
