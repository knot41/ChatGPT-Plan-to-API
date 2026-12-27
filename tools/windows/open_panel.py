"""Open the configured Windows panel, including when the SSH target is offline."""
import json
import socket
import time
import webbrowser
from pathlib import Path

config = Path(__file__).with_name("connection.json")
port = json.loads(config.read_text(encoding="utf-8-sig")).get("panel", 8766)
for attempt in range(30):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            webbrowser.open(f"http://127.0.0.1:{port}/")
            break
    except OSError:
        time.sleep(0.3)
else:
    raise SystemExit("Panel unavailable. Check service.log and the configured port.")
