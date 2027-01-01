"""Synchronous OpenAI Responses adapter, bound to one local account."""

import base64
import sqlite3
import time
import warnings
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
from openai.types.chat import ChatCompletion

from . import accounts, usage


def error_code(exc):
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            for key in ("code", "type"):
                if err.get(key) in (
                    "usage_limit_reached",
                    "subscription_sharing_usage_limit_exceeded",
                ):
                    return err[key]
    if isinstance(exc, RuntimeError):
        return str(exc).split(": ")[-1]
    return getattr(exc, "code", None)


def limit_detail(exc, model):
    """Retain bounded reset hints only, never raw headers or exception text."""
    now = time.time()
    result = dict(model=model, at=now, code=error_code(exc))
    body = getattr(exc, "body", None)
    body = body if isinstance(body, dict) else {}
    headers = getattr(getattr(exc, "response", None), "headers", {})
    for obj in (body.get("error"), body, {"retry_after": headers.get("retry-after")}):
        if not isinstance(obj, dict):
            continue
        for key in ("resets_at", "reset_at", "resets_in_seconds", "retry_after"):
            try:
                n = float(obj.get(key))
            except (ValueError, TypeError, OverflowError):
                continue
            relative = key in ("resets_in_seconds", "retry_after")
            stamp = now + n if relative else n / 1000 if n > 1e12 else n
            if now < stamp <= now + 32 * 86400:
                result["retry_at" if relative else "reset_at"] = int(stamp)
                return result
    return result


def failure_kind(exc):
    status = getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )
    code = error_code(exc)
    if code in ("subscription_sharing_usage_limit_exceeded", "usage_limit_reached"):
        return "plan_limit"
    if status == 401 or code == "subscription_sharing_invalid_user":
        return "authentication"
    if status == 403 or code in (
        "subscription_sharing_user_not_eligible",
        "subscription_sharing_route_not_supported",
        "chatpass_v2_scope_not_authorized",
        "chatpass_v2_invalid_authorization_context",
    ):
        return "permission"
    if status == 429:
        return "rate_limit"
    return "other"


def _smaller_webp(data):
    from io import BytesIO

    from PIL import Image

    try:
        with Image.open(BytesIO(data)) as image:
            if (
                image.mode not in ("RGB", "RGBA")
                or image.info.keys() & {"icc_profile", "exif", "transparency"}
                or image.width * image.height > 8_000_000
                or getattr(image, "is_animated", False)
            ):
                return data
            out = BytesIO()
            image.save(out, "WEBP", lossless=True, method=1, exact=True)
            if out.tell() < len(data):
                with Image.open(out) as check:
                    if (
                        image.convert("RGBA").tobytes()
                        == check.convert("RGBA").tobytes()
                    ):
                        return out.getvalue()
    except (OSError, ValueError, KeyError):
        pass
    return data


def image_part(path, detail="auto", *, lossless_webp=False):
    data = path if isinstance(path, bytes) else Path(path).read_bytes()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if lossless_webp and len(data) <= 1500000:
            data = _smaller_webp(data)
        mime = "webp" if data.startswith(b"RIFF") else "png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "jpeg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        mime = "webp"
    else:
        raise ValueError("Expected a local PNG, JPEG or WebP file")
    return dict(
        type="input_image",
        detail=detail,
        image_url=f"data:image/{mime};base64," + base64.b64encode(data).decode(),
    )


class Responses:
    def __init__(self, client):
        self.client = client

    def create(self, *, model, input, stream=False, store=False, **opts):
        unsupported = opts.keys() - {
            "instructions",
            "reasoning",
            "text",
            "tools",
            "tool_choice",
            "include",
            "parallel_tool_calls",
        }
        if store or unsupported:
            raise ValueError(
                "Unsupported ChatGPT plan options: "
                + ", ".join(sorted(unsupported | ({"store"} if store else set())))
            )
        if isinstance(input, str):
            input = [{"role": "user", "content": input}]
        if not isinstance(input, list) or not input:
            raise ValueError(
                "Provide a prompt or non-empty list of Responses input items."
            )
        items = [
            {**item, "role": "developer"} if item.get("role") == "system" else item
            for item in input
        ]
        events = self._events(model, items, opts)
        if stream:
            return events
        for event in events:
            if event.type == "response.completed":
                response = event.response
        return response

    def _events(self, model, items, opts):
        ok = False
        alias = self.client._request_account()
        start = time.monotonic()
        started = time.time()
        outcome = None
        detail = None
        metering = None
        try:

            def send(token):
                return self.client._sdk.responses.create(
                    model=model,
                    input=items,
                    store=False,
                    stream=True,
                    extra_headers={"Authorization": "Bearer " + token},
                    **opts,
                )

            with self.client._send_for(alias, send) as events:
                for event in events:
                    if event.type in (
                        "response.completed",
                        "response.failed",
                        "response.incomplete",
                        "error",
                    ):
                        response = getattr(event, "response", None)
                        u = getattr(response, "usage", None)
                        if u is not None:
                            metering = u.model_dump()
                        if event.type != "response.completed":
                            error = (
                                getattr(response, "error", None)
                                or getattr(event, "error", None)
                                or event
                            )
                            failure = RuntimeError(
                                f"{event.type}: {getattr(error, 'code', None)}"
                            )
                            failure.body = (
                                error.model_dump()
                                if hasattr(error, "model_dump")
                                else error
                            )
                            raise failure
                        ok = True
                        yield event
                        # Drain any remaining SSE frames so httpx can reuse keep-alive connections.
                        for _ in events:
                            pass
                        return
                    yield event
            raise RuntimeError("Stream ended before response.completed")
        except Exception as exc:
            outcome = failure_kind(exc)
            if outcome == "plan_limit":
                detail = limit_detail(exc, model)
            raise
        finally:
            if self.client._track_outcome and (
                ok or outcome in ("authentication", "plan_limit")
            ):
                try:
                    accounts.record_outcome(
                        alias, started, "ok" if ok else outcome, detail
                    )
                except OSError:
                    warnings.warn("Account status could not be saved.", RuntimeWarning)
            try:
                usage.record(alias, model, start, ok, metering)
            except (sqlite3.Error, OSError):
                warnings.warn(
                    "Usage was not saved. Check disk space and permissions.",
                    RuntimeWarning,
                )


class Completions:
    def __init__(self, responses):
        self.responses = responses

    def create(self, *, model, messages, stream=False, **opts):
        if stream:
            raise ValueError("Use responses.create(stream=True) for streaming.")
        items = []
        for msg in messages:
            role = msg["role"]
            if role not in ("system", "developer", "user", "assistant") or set(msg) - {
                "role",
                "content",
            }:
                raise ValueError(
                    "Chat adapter accepts text and images only. Use Responses for tools."
                )
            content = msg["content"]
            if isinstance(content, list):
                parts = []
                for p in content:
                    if p["type"] == "text":
                        parts.append(dict(type="input_text", text=p["text"]))
                    elif p["type"] == "image_url":
                        image = p["image_url"]
                        parts.append(
                            dict(
                                type="input_image",
                                image_url=image["url"],
                                detail=image.get("detail", "auto"),
                            )
                        )
                    else:
                        raise ValueError("Unsupported chat content")
                content = parts
            items.append(dict(role=role, content=content))
        if opts.keys() - {"instructions", "reasoning"}:
            raise ValueError(
                "Only instructions and reasoning overrides supported in chat adapter"
            )
        r = self.responses.create(model=model, input=items, **opts)
        u = r.usage
        return ChatCompletion(
            id=r.id,
            created=int(r.created_at),
            model=r.model,
            object="chat.completion",
            choices=[
                dict(
                    index=0,
                    finish_reason="stop",
                    message=dict(role="assistant", content=r.output_text),
                )
            ],
            usage=dict(
                prompt_tokens=u.input_tokens,
                completion_tokens=u.output_tokens,
                total_tokens=u.total_tokens,
            )
            if u
            else None,
        )


class OpenAI:
    def __init__(
        self,
        *,
        account=None,
        timeout=180,
        auto_switch=None,
        wait_for_quota=False,
        poll_interval=15,
        quota_wait_timeout=3600,
    ):
        self._track_outcome = True
        self._pinned_account = account
        self.auto_switch = auto_switch
        self.wait_for_quota = wait_for_quota
        if poll_interval <= 0 or quota_wait_timeout <= 0:
            raise ValueError("Quota polling and wait timeout must be positive")
        self.poll_interval = poll_interval
        self.quota_wait_timeout = quota_wait_timeout
        with accounts.registry() as data:
            self.account = accounts.selected(data, account)
        self._http = httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=100, max_keepalive_connections=20, keepalive_expiry=120
            ),
        )
        self._sdk = openai.OpenAI(
            api_key="oauth-only",
            base_url=accounts.API,
            http_client=self._http,
            timeout=timeout,
            max_retries=0,
        )
        self.responses = Responses(self)
        self.chat = SimpleNamespace(completions=Completions(self.responses))
        self.models = SimpleNamespace(list=self.list_models)

    def _request_account(self):
        if self._pinned_account is not None or self.auto_switch is False:
            return self.account
        from . import cockpit

        deadline = time.monotonic() + self.quota_wait_timeout
        recovering = False
        while True:
            decision = cockpit.auto_switch_if_needed(
                force=self.auto_switch is True, recovering=recovering
            )
            if decision["status"] == "disabled":
                return self.account
            if decision["status"] in ("switched", "ok"):
                self.account = decision["account"]
                return decision["account"]
            if not self.wait_for_quota:
                raise RuntimeError(
                    "No eligible replacement account with fresh quota data."
                )
            recovering = True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Quota recovery timed out")
            time.sleep(min(self.poll_interval, remaining))

    def authorized(self, send):
        return self._send_for(self._request_account(), send)

    def _send_for(self, alias, send):
        token = accounts.access(alias)
        try:
            return send(token)
        except openai.AuthenticationError:
            pass
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
        return send(accounts.access(alias, rejected=token))

    def list_models(self):
        def send(token):
            return (
                self._http.get(
                    accounts.API + "/models",
                    headers={"Authorization": "Bearer " + token},
                )
                .raise_for_status()
                .json()
            )

        return [
            m for m in self.authorized(send)["models"] if m.get("visibility") == "list"
        ]

    def generate(
        self, prompt, *, model, images=(), detail="auto", lossless_webp=False, **opts
    ):
        parts = [dict(type="input_text", text=prompt)]
        parts.extend(image_part(p, detail, lossless_webp=lossless_webp) for p in images)
        return self.responses.create(
            model=model, input=[dict(role="user", content=parts)], **opts
        )

    def close(self):
        self._sdk.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
