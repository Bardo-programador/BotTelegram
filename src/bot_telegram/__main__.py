"""Allow running the package via `python -m bot_telegram`."""

from bot_telegram.main import cli

if __name__ == "__main__":
    raise SystemExit(cli())
