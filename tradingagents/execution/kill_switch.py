"""One file that stops all trading while it exists."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

DEFAULT_PATH = Path.home() / ".local" / "aifund" / "STOP"


class TradingStopped(RuntimeError):
    """An order was refused because the kill switch is on."""


class KillSwitch:
    """On while the file exists, whatever it contains, so `touch` works in an emergency.

    It refuses new orders, sells included. It does not cancel orders already sent or
    close positions.
    """

    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)

    def reason(self) -> str | None:
        """Why trading is stopped, or None if it is allowed."""
        try:
            return self.path.read_text(encoding="utf-8").strip() or "no reason given"
        except FileNotFoundError:
            # A dangling link still means somebody put something there.
            return "unreadable stop file" if self.path.is_symlink() else None
        except (OSError, UnicodeDecodeError):
            return "unreadable stop file"

    def check(self) -> None:
        if (reason := self.reason()) is not None:
            raise TradingStopped(f"Trading is stopped ({reason}). Remove {self.path} to allow it again.")

    def stop(self, reason: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        self.path.write_text(f"{stamp} {reason}".strip() + "\n", encoding="utf-8")

    def resume(self) -> None:
        self.path.unlink(missing_ok=True)
