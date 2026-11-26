import asyncio
import json

import httpx
import pytest

from src.llm_provider import (
    LLMProviderError,
    LLMProviderTimeout,
    LMStudioClient,
    OpenAICompatibleClient,
    ProviderUnavailableError,
)


def test_openai_compatible_client_uses_hosted_endpoint_and_bearer_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Concrete translation"}}]},
        )

    client = OpenAICompatibleClient(
        base_url="https://model.example/v1/",
        model="soyuz-qwen35",
        api_key="test-token",
        transport=httpx.MockTransport(handler),
    )

    assert asyncio.run(client.complete([{"role": "user", "content": "Translate"}])) == "Concrete translation"
    assert seen == {
        "url": "https://model.example/v1/chat/completions",
        "authorization": "Bearer test-token",
    }


def test_remote_provider_can_be_built_from_service_environment(monkeypatch):
    from src import main

    monkeypatch.setenv("AI_MOCK_MODE", "false")
    monkeypatch.setenv("AI_PROVIDER", "openai_compatible")
    monkeypatch.setenv("AI_BASE_URL", "https://model.example/v1")
    monkeypatch.setenv("AI_MODEL", "soyuz-qwen35")
    monkeypatch.setenv("AI_API_KEY", "server-only-token")

    client = main.get_llm_client()

    assert isinstance(client, OpenAICompatibleClient)
    assert client.base_url == "https://model.example/v1"
    assert client.model == "soyuz-qwen35"
    assert client.api_key == "server-only-token"


def test_lm_studio_client_sends_openai_compatible_request():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "Готово"}}
                ]
            },
        )

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="deepseek-local",
        api_key="lm-studio",
        transport=httpx.MockTransport(handler),
    )

    result = asyncio.run(
        client.complete(
            [{"role": "user", "content": "Сделай короче: длинный текст"}],
            json_mode=True,
        )
    )

    assert result == "Готово"
    assert seen["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert seen["body"]["model"] == "deepseek-local"
    assert seen["body"]["response_format"] == {"type": "json_object"}


def test_lm_studio_client_reports_http_errors():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="server unavailable")

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="deepseek-local",
        api_key="lm-studio",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProviderUnavailableError, match="Model provider returned HTTP 503"):
        asyncio.run(client.complete([{"role": "user", "content": "Проверка"}]))


def test_lm_studio_client_maps_connection_failure_to_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen-local",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProviderUnavailableError, match="Model provider is unavailable"):
        asyncio.run(client.complete([{"role": "user", "content": "Проверка"}]))


def test_lm_studio_client_maps_timeout_to_gateway_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow response", request=request)

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen-local",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(LLMProviderTimeout, match="Model provider request timed out"):
        asyncio.run(client.complete([{"role": "user", "content": "Проверка"}]))


def test_lm_studio_client_can_disable_reasoning_for_local_models():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Готово"}}]},
        )

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen3.5-4b",
        reasoning_effort="none",
        transport=httpx.MockTransport(handler),
    )

    assert asyncio.run(client.complete([{"role": "user", "content": "Проверка"}])) == "Готово"
    assert seen["body"]["reasoning_effort"] == "none"


def test_lm_studio_client_sends_configured_token_budget():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Готово"}}]},
        )

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen3.5-4b",
        max_tokens=321,
        transport=httpx.MockTransport(handler),
    )

    assert asyncio.run(client.complete([{"role": "user", "content": "Проверка"}])) == "Готово"
    assert seen["body"]["max_tokens"] == 321


def test_lm_studio_client_retries_json_mode_without_unsupported_format():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        attempts.append(body)
        if len(attempts) == 1:
            return httpx.Response(400, text="response_format is unsupported")
        if len(attempts) == 2:
            assert body["response_format"]["type"] == "json_schema"
            return httpx.Response(400, text="json schema is unsupported")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{\"summary\":\"Готово\"}"}}]},
        )

    client = LMStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen3.5-4b",
        reasoning_effort="none",
        transport=httpx.MockTransport(handler),
    )

    result = asyncio.run(
        client.complete([{"role": "user", "content": "Сводка"}], json_mode=True)
    )

    assert result == '{"summary":"Готово"}'
    assert "response_format" in attempts[0]
    assert attempts[1]["response_format"]["type"] == "json_schema"
    assert "response_format" not in attempts[2]
