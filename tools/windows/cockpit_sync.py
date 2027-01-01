"""Windows companion. All paths and SSH options come from the local machine."""

import argparse
import json
import logging
import os
import re
import socket
import subprocess
import time
from http.client import HTTPConnection
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Thread

import desktop
import panel
from cockpit_quota import fetch

CONFIG = desktop.DIR / "connection.json"


def post(port, action, **payload):
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        client.request(
            "POST",
            "/api/" + action,
            json.dumps(payload),
            {
                "Origin": f"http://127.0.0.1:{port}",
                "X-VLM": "1",
                "Content-Type": "application/json",
            },
        )
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(response.status)
        return json.loads(response.read())
    finally:
        client.close()


def push(cli, port, job):
    start = time.monotonic()
    claim = post(port, "cockpit-start", name=job["name"], ticket=job["ticket"])
    try:
        result = fetch(cli, job["email"])
    except Exception:
        result = {"error": "cli"}
    post(port, "cockpit-push", name=job["name"], ticket=claim["ticket"], **result)
    logging.info(
        "Quota %s in %.1fs", result.get("error", "updated"), time.monotonic() - start
    )


def ssh_command(config, port):
    host = config.get("host")
    if not host:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", host):
        raise ValueError("Use a Windows OpenSSH Host alias")
    ssh = Path(os.environ["SystemRoot"]) / "System32/OpenSSH/ssh.exe"
    command = [
        str(ssh),
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]
    return command + ["-N", "-L", f"127.0.0.1:{port}:127.0.0.1:{port}", host]


def addresses():
    try:
        return frozenset(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        return frozenset()


def interrupted():
    return desktop.STOP.exists() or panel.paused.is_set() or panel.retry.is_set()


def wait(seconds, tunnel=None, watch=False):
    end = time.monotonic() + seconds
    before = addresses() if watch else None
    check = time.monotonic() + 5
    while time.monotonic() < end and not interrupted():
        if tunnel and tunnel.poll() is not None:
            break
        if watch and time.monotonic() >= check:
            if addresses() != before or not desktop.settings()["reconnect"]:
                return True
            check = time.monotonic() + 5
        time.sleep(0.4)
    return False


def summary(data):
    # Only retain display fields in process memory, never the account payload.
    return dict(
        at=int(time.time()),
        accounts=[
            dict(
                name=u["name"],
                health=u.get("health", "saved"),
                calls=sum(
                    r["calls"] for r in data["rows"] if r["account"] == u["name"]
                ),
                tokens=sum(
                    r["total"] or 0 for r in data["rows"] if r["account"] == u["name"]
                ),
            )
            for u in data["accounts"]
        ],
    )


def jobs(config, port):
    if not config.get("cli"):
        post(port, "status", days=1)
        return []
    return post(port, "cockpit-jobs")["jobs"]


def sync_due(tasks, cli, port, work):
    """Start one independent query per due account, including late arrivals."""
    for name, thread in list(tasks.items()):
        if not thread.is_alive():
            del tasks[name]

    def run(job):
        try:
            push(cli, port, job)
        except Exception as exc:
            logging.warning("Quota transfer failed: %s", type(exc).__name__)

    started = 0
    for job in work:
        name = job["name"]
        if len(tasks) >= 4:
            break
        if name in tasks:
            continue
        thread = Thread(target=run, args=(job,), daemon=False)
        thread.start()
        tasks[name] = thread
        started += 1
    if started:
        logging.info("Quota dispatched=%d active=%d", started, len(tasks))


def supervise(config, launcher=ssh_command, read_jobs=jobs):
    port = config.get("port", 8765)
    local = config.get("panel", 8766)
    if port == local or not all(
        type(v) is int and 1024 <= v <= 65535 for v in (port, local)
    ):
        raise ValueError("Choose distinct non-privileged ports")
    command = launcher(config, port)
    panel.start(local, port)
    snapshot_due = 0
    logging.info("Local panel ready on port %d", local)
    delay = 5
    tasks = {}
    try:
        while not desktop.STOP.exists():
            while panel.paused.is_set() and not desktop.STOP.exists():
                panel.state.update(phase="paused", due=0)
                time.sleep(0.4)
            if desktop.STOP.exists():
                break
            if panel.retry.is_set():
                delay = 5
                panel.retry.clear()
            panel.state.update(phase="connecting", due=0)
            tunnel = None
            try:
                if command:
                    tunnel = subprocess.Popen(
                        command,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    logging.info("SSH starting pid=%d", tunnel.pid)
                    wait(2, tunnel)
                failures = 0
                while not interrupted() and (not tunnel or tunnel.poll() is None):
                    try:
                        work = read_jobs(config, port)
                        if panel.state["phase"] != "online":
                            logging.info("Connected")
                        panel.state.update(
                            phase="online", last=int(time.time()), attempts=0
                        )
                        delay = 5
                        failures = 0
                        sync_due(tasks, config.get("cli"), port, work)
                        if time.monotonic() >= snapshot_due:
                            snapshot_due = time.monotonic() + 60
                            try:
                                panel.state["summary"] = summary(
                                    post(port, "status", days=7)
                                )
                            except (
                                OSError,
                                ValueError,
                                KeyError,
                                TypeError,
                                RuntimeError,
                            ):
                                logging.warning("Usage summary unavailable")
                    except Exception as exc:
                        failures += 1
                        logging.warning("Heartbeat failed: %s", type(exc).__name__)
                        panel.state.update(phase="connecting")
                        if failures >= 2:
                            break
                    wait(2, tunnel)
            except OSError as exc:
                logging.warning("Launch failed: %s", type(exc).__name__)
            finally:
                if tunnel and tunnel.poll() is None:
                    tunnel.terminate()
                    tunnel.wait()
            if interrupted():
                continue
            panel.state["attempts"] += 1
            if desktop.settings()["reconnect"]:
                panel.state.update(phase="waiting", due=int(time.time()) + delay)
                logging.info("Retry in %ds", delay)
                changed = wait(delay, watch=True)
                delay = 5 if changed else min(120, delay * 2)
            while not interrupted() and not desktop.settings()["reconnect"]:
                panel.state.update(phase="offline", due=0)
                time.sleep(0.5)
    finally:
        for thread in tasks.values():
            thread.join()


def main(config=None, launcher=ssh_command, read_jobs=jobs):
    parser = argparse.ArgumentParser()
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--enable-startup", action="store_true")
    args = parser.parse_args()
    if args.stop:
        desktop.STOP.touch()
        return
    if args.enable_startup:
        if not desktop.configure(dict(startup=True, hidden=True, reconnect=True)):
            raise SystemExit("Startup configuration failed")
        return
    with desktop.acquire():
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(message)s",
            handlers=[
                RotatingFileHandler(
                    desktop.DIR / "service.log", maxBytes=128000, backupCount=1
                )
            ],
        )
        try:
            supervise(
                config or json.loads(CONFIG.read_text(encoding="utf-8-sig")),
                launcher,
                read_jobs,
            )
        except KeyboardInterrupt:
            pass
        except Exception as exc:
            logging.error("Service stopped: %s", type(exc).__name__)
            raise


if __name__ == "__main__":
    main()
