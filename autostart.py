"""Starting Auction Codex Sync with Windows: a value in the user's own Run key (HKCU, no admin rights),
which starts the helper hidden in the tray. The key itself is the setting: what Windows will run is
what the switch shows, also after the entry was removed in Task Manager's Startup tab."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "AuctionCodexSync"
OLD_NAME = "ForeverFlipSync"  # the entry's name before the rename: moved to NAME when it is written

try:
    import winreg
except ImportError:  # not Windows
    winreg = None


def available() -> bool:
    return winreg is not None and os.name == "nt"


def command(executable=None, script=None) -> str:
    """The command Windows runs at sign-in: the packaged helper, or pythonw with this script."""
    if executable is None and getattr(sys, "frozen", False):
        executable = sys.executable
    if executable is not None:
        parts = [str(pathlib.Path(executable).resolve())]
    else:
        python = pathlib.Path(sys.executable)
        windowless = python.with_name("pythonw.exe")  # no console window at sign-in
        script = script or pathlib.Path(__file__).resolve().with_name("auctioncodex_sync.py")
        parts = [str(windowless if windowless.exists() else python), str(script)]
    return subprocess.list2cmdline(parts + ["--tray"])


def current() -> str | None:
    """The command registered now, None when there is none."""
    if not available():
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            for name in (NAME, OLD_NAME):
                try:
                    value, _ = winreg.QueryValueEx(key, name)
                    return str(value)
                except OSError:
                    pass
    except OSError:
        pass
    return None


def _old_entry() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, OLD_NAME)
            return True
    except OSError:
        return False


def enabled() -> bool:
    return current() is not None


def enable(cmd: str | None = None) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, cmd or command())
        try:
            winreg.DeleteValue(key, OLD_NAME)
        except OSError:
            pass


def disable() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for name in (NAME, OLD_NAME):
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
    except FileNotFoundError:
        pass


def refresh() -> bool:
    """When it is on, points the entry at this helper (it may have been moved or replaced by an
    update). True when the entry was changed. Only the packaged helper does it: a run from the
    sources (development, tests) never takes the entry over from the installed one."""
    if not getattr(sys, "frozen", False):
        return False
    old = current()
    if old is None or (old == command() and not _old_entry()):
        return False
    enable()
    return True
