from .score import ScoreStrategy


def momentum(hold: int = 3) -> ScoreStrategy:
    """The baseline: the strongest 12-month returns, skipping the latest month."""
    return ScoreStrategy(name=f"momentum_12_1_top{hold}", feature="momentum_12_1", hold=hold)
