"""No-op prototype CLI for the idle watch loop.

This is the "script that does nothing" the plan calls for: it hosts the real
``IdleWatchLoop`` state machine but in ``--mode dummy`` uses a fake observer
and a stderr-only injector, so we can eyeball ladder behaviour at the
2s / 5s / 10s / 30s manual test windows before wiring the logic into the
Codex wrapper copy.

Usage::

    python -m ai_wrappers.prototype_idle_loop --mode dummy --max-ticks 5
    python -m ai_wrappers.prototype_idle_loop --mode dab --window "Codex"

In ``--mode dab``, ``--window`` is a regex matched against window titles via
``dab_find_window``. DAB must be available (see ``_dab_bridge.py``).
"""

from __future__ import annotations

import sys

from ai_wrappers.idle_watch_loop import run_cli


def main() -> int:
    return run_cli(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
