"""Per-user Windows companion. Only fixed commands are registered for logon."""

import json
import logging
import msvcrt
import sys
import winreg
from pathlib import Path

DIR = Path(__file__).resolve().parent
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "PlanApiCompanion"
CONFIG = DIR / "preferences.json"
STOP = DIR / "stop"
failed = False


def command(hidden):
    exe = Path(sys.executable).with_name("pythonw.exe" if hidden else "python.exe")
    return f'"{exe}" -B "{DIR / "cockpit_sync.py"}"'


def settings():
    opts = dict(hidden=True, reconnect=True)
    if CONFIG.exists():
        opts.update(json.loads(CONFIG.read_text()))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        try:
            val = winreg.QueryValueEx(key, NAME)[0]
        except FileNotFoundError:
            val = None
    opts["startup"] = val in (command(True), command(False))
    if opts["startup"]:
        opts["hidden"] = val == command(True)
    return dict(**opts, failed=failed)


def configure(p):
    global failed
    try:
        if set(p) != {"startup", "reconnect", "hidden"} or any(
            type(v) is not bool for v in p.values()
        ):
            raise ValueError
        if not (DIR / "cockpit_sync.py").is_file():
            raise FileNotFoundError
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
        ) as key:
            try:
                existing = winreg.QueryValueEx(key, NAME)[0]
            except FileNotFoundError:
                existing = None
            if existing not in (None, command(True), command(False)):
                raise RuntimeError("Startup entry conflict")
            if p["startup"]:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command(p["hidden"]))
            elif existing:
                winreg.DeleteValue(key, NAME)
        temp = CONFIG.with_suffix(".tmp")
        temp.write_text(json.dumps({k: p[k] for k in ("hidden", "reconnect")}))
        temp.replace(CONFIG)
        failed = False
    except Exception as exc:
        logging.error("Settings failed: %s", type(exc).__name__)
        failed = True
    return not failed


def acquire():
    DIR.mkdir(exist_ok=True)
    handle = (DIR / "instance.lock").open("a+b")
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        raise SystemExit("Companion already running")
    STOP.unlink(missing_ok=True)
    return handle
