import pytest
from fastapi.testclient import TestClient

import src.main as main
from src.llm_provider import LLMProviderTimeout, ProviderUnavailableError
from src.main import MAX_TEXT_LENGTH, app

client = TestClient(app)
EXPECTED_RESPONSE_FIELDS = {
    "input_text",
    "result",
    "action",
    "source_lang",
    "target_lang",
    "correlation_id",
    "mock",
}


def test_translate_uses_shared_contract_and_correlation_id(monkeypatch):
    monkeypatch.setenv("AI_MOCK_MODE", "true")
    response = client.post(
        "/translate",
        json={"text": "Hello world", "source_lang": "en", "target_lang": "ru"},
        headers={"X-Correlation-ID": "translate-test-1"},
    )

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "translate-test-1"
    assert response.json() == {
        "input_text": "Hello world",
        "result": "[mock en->ru] Hello world",
        "action": "translate",
        "source_lang": "en",
        "target_lang": "ru",
        "correlation_id": "translate-test-1",
        "mock": True,
    }
    assert set(response.json()) == EXPECTED_RESPONSE_FIELDS


def test_translate_defaults_source_language_to_auto(monkeypatch):
    monkeypatch.setenv("AI_MOCK_MODE", "true")
    response = client.post("/translate", json={"text": "Bonjour", "target_lang": "en"})

    assert response.status_code == 200
    assert response.json()["source_lang"] == "auto"


def test_translate_accepts_an_additional_supported_language(monkeypatch):
    monkeypatch.setenv("AI_MOCK_MODE", "true")

    response = client.post(
        "/translate",
        json={"text": "Bom dia", "source_lang": "pt", "target_lang": "ru"},
    )

    assert response.status_code == 200
    assert response.json()["source_lang"] == "pt"


def test_language_names_match_the_full_supported_language_contract():
    assert set(main._LANGUAGE_NAMES) == main.SUPPORTED_LANGUAGES


@pytest.mark.parametrize("language", ["tg", "hy", "uz", "kk", "av"])
def test_new_priority_languages_are_accepted_by_translate(language, monkeypatch):
    monkeypatch.setenv("AI_MOCK_MODE", "true")

    response = client.post(
        "/translate",
        json={"text": "Sample construction instruction", "source_lang": "en", "target_lang": language},
    )

    assert response.status_code == 200
    assert response.json()["target_lang"] == language


def test_translate_uses_configured_lm_studio(monkeypatch):
    class FakeClient:
        async def complete(self, messages, **kwargs):
            assert messages[-1]["role"] == "user"
            return "Привет, мир"

    monkeypatch.setenv("AI_MOCK_MODE", "false")
    monkeypatch.setenv("AI_PROVIDER", "lmstudio")
    monkeypatch.setattr(main, "get_llm_client", lambda: FakeClient())

    response = client.post(
        "/translate",
        json={"text": "Hello world", "source_lang": "en", "target_lang": "ru"},
    )

    assert response.status_code == 200
    assert response.json()["result"] == "Привет, мир"
    assert response.json()["mock"] is False


def test_translate_and_assist_share_openapi_response_model():
    schema = app.openapi()
    translate_response = schema["paths"]["/translate"]["post"]["responses"]["200"]
    assist_response = schema["paths"]["/assist"]["post"]["responses"]["200"]

    assert translate_response["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TextOperationResponse"
    }
    assert assist_response["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TextOperationResponse"
    }


def test_translate_rejects_empty_text():
    response = client.post(
        "/translate", json={"text": "   ", "source_lang": "en", "target_lang": "ru"}
    )

    assert_validation_error(response, "text", "Text must not be empty")


def test_translate_rejects_text_over_limit():
    response = client.post(
        "/translate",
        json={"text": "x" * (MAX_TEXT_LENGTH + 1), "target_lang": "ru"},
    )

    assert_validation_error(response, "text", "at most 5000 characters")


def test_translate_rejects_unsupported_language():
    response = client.post(
        "/translate", json={"text": "Hello", "source_lang": "en", "target_lang": "xx"}
    )

    assert_validation_error(response, "target_lang", "Unsupported language 'xx'")


def test_translate_returns_503_when_mock_is_disabled(monkeypatch):
    monkeypatch.setenv("AI_MOCK_MODE", "false")
    response = client.post(
        "/translate", json={"text": "Hello", "source_lang": "en", "target_lang": "ru"}
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ai_provider_unavailable"


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/translate", {"text": "Hello", "source_lang": "en", "target_lang": "ru"}),
        ("/assist", {"text": "Hello", "action": "formal"}),
    ],
)
def test_text_endpoints_return_503_if_provider_is_unreachable(monkeypatch, path, payload):
    class OfflineClient:
        async def complete(self, *_args, **_kwargs):
            raise ProviderUnavailableError("LM Studio is unavailable")

    monkeypatch.setenv("AI_MOCK_MODE", "false")
    monkeypatch.setenv("AI_PROVIDER", "lmstudio")
    monkeypatch.setattr(main, "get_llm_client", lambda: OfflineClient())

    response = client.post(path, json=payload)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ai_provider_unavailable"


def test_translate_returns_504_when_provider_times_out(monkeypatch):
    class SlowClient:
        async def complete(self, *_args, **_kwargs):
            raise LLMProviderTimeout("LM Studio request timed out")

    monkeypatch.setenv("AI_MOCK_MODE", "false")
    monkeypatch.setenv("AI_PROVIDER", "lmstudio")
    monkeypatch.setattr(main, "get_llm_client", lambda: SlowClient())

    response = client.post(
        "/translate",
        json={"text": "Hello", "source_lang": "en", "target_lang": "ru"},
    )

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "provider_timeout"


def test_translate_logs_metadata_without_text(monkeypatch, caplog):
    monkeypatch.setenv("AI_MOCK_MODE", "true")
    secret_text = "private-message-never-log"

    with caplog.at_level("INFO", logger="soyuz.ai"):
        response = client.post(
            "/translate",
            json={"text": secret_text, "source_lang": "en", "target_lang": "ru"},
        )

    assert response.status_code == 200
    assert "action=translate" in caplog.text
    assert "text_length=25" in caplog.text
    assert secret_text not in caplog.text


def assert_validation_error(response, field: str, message: str) -> None:
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["correlation_id"]
    assert any(
        detail["field"] == field and message in detail["message"]
        for detail in body["error"]["details"]
    )


def test_auto_source_reaches_provider_without_language_lookup_error(monkeypatch):
    class FakeClient:
        async def complete(self, messages, **kwargs):
            assert "(auto)" in messages[-1]["content"]
            assert "Avar (av)" in messages[-1]["content"]
            return "provider-result"

    monkeypatch.setattr(main, "get_llm_client", lambda: FakeClient())
    response = client.post("/translate", json={"text": "Concrete", "target_lang": "av"})
    assert response.status_code == 200
    assert response.json()["result"] == "provider-result"
    assert response.json()["mock"] is False
