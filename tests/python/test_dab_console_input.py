import ctypes
import importlib.util
import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(not hasattr(ctypes, "windll"), reason="Windows-only DAB console input")


def _load_dab_module():
    path = Path(__file__).resolve().parents[2] / "src" / "automation" / "python" / "dab.py"
    spec = importlib.util.spec_from_file_location("wizard_dab_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_console_shift_tab_uses_virtual_key_records_not_escape_text():
    dab = _load_dab_module()

    records = dab._console_records_for_keys("shift+{TAB}")

    assert len(records) == 4
    assert records[0].Event.KeyEvent.bKeyDown == 1
    assert records[0].Event.KeyEvent.wVirtualKeyCode == dab.VK_MAP["SHIFT"]
    assert records[1].Event.KeyEvent.bKeyDown == 1
    assert records[1].Event.KeyEvent.wVirtualKeyCode == dab.VK_MAP["TAB"]
    assert records[1].Event.KeyEvent.wVirtualScanCode != 0
    assert records[1].Event.KeyEvent.dwControlKeyState & dab.SHIFT_PRESSED
    assert records[2].Event.KeyEvent.bKeyDown == 0
    assert records[2].Event.KeyEvent.wVirtualKeyCode == dab.VK_MAP["TAB"]
    assert records[3].Event.KeyEvent.bKeyDown == 0
    assert (records[3].Event.KeyEvent.dwControlKeyState & dab.SHIFT_PRESSED) == 0


def test_console_ctrl_u_carries_control_character():
    dab = _load_dab_module()

    records = dab._console_records_for_keys("ctrl+u")

    assert len(records) == 4
    assert records[1].Event.KeyEvent.bKeyDown == 1
    assert records[1].Event.KeyEvent.wVirtualKeyCode == ord("U")
    assert records[1].Event.KeyEvent.uChar.UnicodeChar == "\x15"
    assert records[1].Event.KeyEvent.dwControlKeyState & dab.LEFT_CTRL_PRESSED
