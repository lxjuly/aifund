import pytest

from aifund.cli import main
from tradingagents.execution.kill_switch import KillSwitch, TradingStopped


@pytest.fixture
def switch(tmp_path):
    return KillSwitch(tmp_path / "data" / "STOP")


def test_trading_is_allowed_without_a_stop_file(switch):
    assert switch.reason() is None
    switch.check()


def test_stop_and_resume(switch):
    switch.stop("prices look wrong")
    assert switch.reason().endswith("prices look wrong")
    with pytest.raises(TradingStopped, match="prices look wrong"):
        switch.check()
    switch.resume()
    switch.resume()  # Resuming twice is harmless.
    assert switch.reason() is None


def test_anything_at_the_path_stops_trading(tmp_path):
    (tmp_path / "empty").touch()
    (tmp_path / "folder").mkdir()
    (tmp_path / "binary").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "dangling").symlink_to(tmp_path / "nowhere")
    for name in ("empty", "folder", "binary", "dangling"):
        assert KillSwitch(tmp_path / name).reason(), name


def test_command_line(switch, capsys):
    for args, said in [(["status"], "allowed"), (["stop", "bad", "data"], "bad data"),
                       (["status"], "stopped"), (["resume"], "allowed"), (["status"], "allowed")]:
        main(args, switch)
        assert said in capsys.readouterr().out
