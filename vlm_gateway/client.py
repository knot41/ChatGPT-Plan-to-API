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


def image_part(path, detail="auto"):
    data = path if isinstance(path, bytes) else Path(path).read_bytes()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "png"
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
        start = time.monotonic()
        ok = False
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

            with self.client.authorized(send) as events:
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
                            raise RuntimeError(
                                f"{event.type}: {getattr(error, 'code', None)}"
                            )
                        ok = True
                        yield event
                        return
                    yield event
            raise RuntimeError("Stream ended before response.completed")
        finally:
            try:
                usage.record(self.client.account, model, start, ok, metering)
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
    def __init__(self, *, account=None, timeout=180):
        with accounts.registry() as data:
            self.account = accounts.selected(data, account)
        self._http = httpx.Client(timeout=timeout, follow_redirects=False)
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

    def authorized(self, send):
        token = accounts.access(self.account)
        try:
            return send(token)
        except openai.AuthenticationError:
            pass
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
        return send(accounts.access(self.account, rejected=token))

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

    def generate(self, prompt, *, model, images=(), detail="auto", **opts):
        parts = [dict(type="input_text", text=prompt)]
        parts.extend(image_part(p, detail) for p in images)
        return self.responses.create(
            model=model, input=[dict(role="user", content=parts)], **opts
        )

    def close(self):
        self._sdk.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
