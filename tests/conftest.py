"""Global Pytest test configuration and environment isolation for Windows J.A.R.V.I.S."""
from __future__ import annotations

import os
import sys
import pytest

# Ensure Windows Tcl/Tk libraries are deterministically located
tcl_dir = os.path.join(sys.prefix, "tcl", "tcl8.6")
tk_dir = os.path.join(sys.prefix, "tcl", "tk8.6")
if os.path.exists(tcl_dir):
    os.environ["TCL_LIBRARY"] = tcl_dir
if os.path.exists(tk_dir):
    os.environ["TK_LIBRARY"] = tk_dir


@pytest.fixture(autouse=True)
def clean_system_state():
    """Ensure global keyboard hooks and COM sessions are cleanly unhooked between test runs."""
    yield
    try:
        import keyboard
        keyboard.unhook_all()
    except Exception:
        pass
    try:
        import pythoncom
        pythoncom.CoUninitialize()
    except Exception:
        pass
