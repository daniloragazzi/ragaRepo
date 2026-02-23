"""
RoboRagazzi — Backtest Replay Launcher

Starts the interactive replay server with a TradingView chart
and a draggable control panel for replay configuration.

Usage:
    python replay_btc.py                 # default port 8088
    python replay_btc.py --port 9000     # custom port
"""
from __future__ import annotations

import asyncio
import io
import sys
import webbrowser

if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import uvicorn


def main() -> None:
    port = 8088
    for i, arg in enumerate(sys.argv[1:]):
        if arg == "--port" and i + 2 < len(sys.argv):
            port = int(sys.argv[i + 2])

    print()
    print("=" * 56)
    print("  RoboRagazzi — Backtest Replay")
    print("=" * 56)
    print(f"  Server:  http://localhost:{port}")
    print(f"  Press Ctrl+C to stop")
    print("=" * 56)
    print()

    webbrowser.open(f"http://localhost:{port}")

    uvicorn.run(
        "robo.replay.server:create_app",
        factory=True,
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    main()
