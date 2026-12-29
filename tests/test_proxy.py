import threading
from unittest.mock import MagicMock

import openai
import pytest

from vlm_gateway import proxy


def test_proxy(monkeypatch):
    key = "a" * 32
    factory = MagicMock()
    monkeypatch.setattr(proxy, "OpenAI", factory)
    client = factory.return_value.__enter__.return_value
    client.models.list.return_value = [{"slug": "demo"}]
    create = client.chat.completions.create
    create.return_value.model_dump.return_value = dict(
        id="test",
        created=1,
        model="demo",
        object="chat.completion",
        choices=[
            dict(
                index=0,
                finish_reason="stop",
                message=dict(role="assistant", content="ok"),
            )
        ],
    )
    with proxy.make_server(0, None, 2, key) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            with openai.OpenAI(api_key=key, base_url=url, max_retries=0) as sdk:
                assert sdk.models.list().data[0].id == "demo"
                kwargs = dict(model="demo", messages=[dict(role="user", content="hi")])
                assert (
                    sdk.chat.completions.create(**kwargs).choices[0].message.content
                    == "ok"
                )
                with pytest.raises(openai.BadRequestError):
                    sdk.chat.completions.create(**kwargs, stream=True)
                server.slots.acquire()
                server.slots.acquire()
                try:
                    with pytest.raises(openai.InternalServerError) as busy:
                        sdk.chat.completions.create(**kwargs)
                    assert busy.value.status_code == 503
                finally:
                    server.slots.release()
                    server.slots.release()
                create.side_effect = RuntimeError(
                    "error: subscription_sharing_usage_limit_exceeded"
                )
                with pytest.raises(openai.RateLimitError):
                    sdk.chat.completions.create(**kwargs)
            with openai.OpenAI(api_key="wrong", base_url=url, max_retries=0) as sdk:
                with pytest.raises(openai.AuthenticationError):
                    sdk.models.list()
        finally:
            server.shutdown()
            thread.join()
