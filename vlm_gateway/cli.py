import argparse
import json
import sys
import time

import httpx
import jwt
import openai
import requests

from . import OpenAI, accounts, report


def show(rows, as_json=False):
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    elif not rows:
        print("No records.")
    else:
        lines = [list(rows[0])] + [
            ["-" if v is None else str(v) for v in row.values()] for row in rows
        ]
        widths = [max(map(len, col)) for col in zip(*lines)]
        for line in lines:
            print("  ".join(s.ljust(w) for s, w in zip(line, widths)).rstrip())


def run():
    parser = argparse.ArgumentParser(
        description="ChatGPT-Plan-to-API · Call the Responses API with your ChatGPT plan"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    proxy = sub.add_parser("proxy", help="Start a loopback Chat Completions adapter")
    proxy.add_argument("--port", type=int, default=8767)
    proxy.add_argument("--account")
    proxy.add_argument("--workers", type=int, choices=range(1, 17), default=4)
    web = sub.add_parser("web", help="Start the local web console")
    web.add_argument(
        "--cockpit",
        action="store_true",
        help="Enable optional Cockpit Tools quota sync",
    )
    web.add_argument("--port", type=int, default=8765)
    for cmd, msg in [
        ("login", "Add or renew an account"),
        ("switch", "Select the default account"),
        ("logout", "Revoke the session and clear local credentials"),
    ]:
        sub.add_parser(cmd, help=msg).add_argument("name")
    for cmd, msg in [
        ("accounts", "Show local registrations"),
        ("models", "List available models"),
        ("usage", "Summarize local usage"),
        ("ask", "Run one inference"),
    ]:
        p = sub.add_parser(cmd, help=msg)
        if cmd != "ask":
            p.add_argument("--json", action="store_true")
        if cmd != "accounts":
            p.add_argument("-a", "--account")
        if cmd == "usage":
            p.add_argument("--days", type=int)
        if cmd == "ask":
            p.add_argument("prompt")
            p.add_argument("-m", "--model", required=True)
            p.add_argument("-i", "--image", action="append", default=[])
            p.add_argument("--detail", choices=["auto", "low", "high"], default="auto")
    a = parser.parse_args()
    if a.cmd == "proxy":
        from .proxy import serve_proxy

        serve_proxy(a.port, a.account, a.workers)
    elif a.cmd == "web":
        from .web import serve

        serve(a.port, cockpit=a.cockpit)
    elif a.cmd == "login":
        print(
            "ChatGPT-Plan-to-API · Use your ChatGPT plan. Credentials are saved locally for automatic renewal."
        )
        accounts.login(a.name)
        print("Active:", a.name)
    elif a.cmd == "switch":
        accounts.switch(a.name)
        print("Active:", a.name)
    elif a.cmd == "logout":
        if accounts.logout(a.name):
            print("Signed out:", a.name)
        else:
            print(
                "Local tokens cleared. Remote revocation unconfirmed. Check ChatGPT Settings.",
                file=sys.stderr,
            )
    elif a.cmd == "accounts":
        with accounts.registry() as d:
            rows = []
            for alias, item in d["accounts"].items():
                s = item.get("session")
                state = (
                    "signed out"
                    if not s
                    else (
                        "refresh on use"
                        if time.time() + 90 >= s["expires"]
                        else "saved"
                    )
                )
                rows.append(
                    dict(
                        active="*" if alias == d["active"] else "",
                        alias=alias,
                        email=item["email"],
                        session=state,
                    )
                )
            show(rows, a.json)
    elif a.cmd == "usage":
        show(report(a.account, a.days), a.json)
    else:
        with OpenAI(account=a.account) as client:
            if a.cmd == "models":
                show(
                    [
                        dict(
                            model=m["slug"],
                            name=m.get("display_name"),
                            inputs=m.get("input_modalities"),
                        )
                        for m in client.models.list()
                    ],
                    a.json,
                )
            else:
                r = client.generate(
                    a.prompt, model=a.model, images=a.image, detail=a.detail
                )
                print("Account:", client.account, file=sys.stderr)
                print(r.output_text)
                if r.usage:
                    print(r.usage.model_dump_json(), file=sys.stderr)


def main():
    try:
        run()
    except KeyboardInterrupt:
        raise SystemExit(130)
    except openai.APIError as e:
        raise SystemExit(
            f"OpenAI {getattr(e, 'status_code', '')} {e.code or type(e).__name__}"
        )
    except httpx.HTTPStatusError as e:
        raise SystemExit(f"HTTP {e.response.status_code}")
    except (jwt.PyJWTError, requests.RequestException, httpx.RequestError) as e:
        raise SystemExit(type(e).__name__)
    except (ValueError, RuntimeError, OSError, KeyError) as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
