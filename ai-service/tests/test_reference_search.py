import asyncio
import httpx
import pytest

from src.llm_provider import LLMProviderTimeout, ProviderUnavailableError
from src.reference_search import search_wikipedia_term


def test_search_uses_source_language_wiki_and_safe_wiki_url():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["params"] = dict(request.url.params)
        seen["user_agent"] = request.headers.get("user-agent")
        seen["api_user_agent"] = request.headers.get("api-user-agent")
        return httpx.Response(
            200,
            json={
                "query": {"pages": [
                    {
                        "title": "Армирование бетона",
                        "extract": "Способ усиления бетона сталью.",
                    }
                ]}
            },
        )

    result = asyncio.run(
        search_wikipedia_term(
            "армирование",
            "ru",
            transport=httpx.MockTransport(handler),
        )
    )

    assert "https://ru.wikipedia.org/w/api.php" in seen["url"]
    assert seen["params"]["action"] == "query"
    assert seen["params"]["generator"] == "search"
    assert seen["params"]["gsrsearch"] == "армирование"
    assert "https://github.com/kancerio/soyuz" in seen["user_agent"]
    assert "Bot/" in seen["user_agent"]
    assert seen["api_user_agent"] == seen["user_agent"]
    assert result == {
        "title": "Армирование бетона",
        "url": "https://ru.wikipedia.org/wiki/%D0%90%D1%80%D0%BC%D0%B8%D1%80%D0%BE%D0%B2%D0%B0%D0%BD%D0%B8%D0%B5_%D0%B1%D0%B5%D1%82%D0%BE%D0%BD%D0%B0",
        "extract": "Способ усиления бетона сталью.",
        "language": "ru",
    }


def test_search_returns_none_when_no_article_matches():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"query": {"pages": []}})

    result = asyncio.run(
        search_wikipedia_term(
            "несуществующий термин", "ru", transport=httpx.MockTransport(handler)
        )
    )

    assert result is None


def test_search_treats_wikipedia_404_as_no_matching_source():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    result = asyncio.run(
        search_wikipedia_term(
            "термин", "ru", transport=httpx.MockTransport(handler)
        )
    )

    assert result is None


def test_search_maps_remote_rate_limit_to_provider_unavailable():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with pytest.raises(ProviderUnavailableError, match="HTTP 503"):
        asyncio.run(
            search_wikipedia_term(
                "термин", "ru", transport=httpx.MockTransport(handler)
            )
        )


def test_search_maps_remote_timeout_to_provider_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(LLMProviderTimeout, match="search timed out"):
        asyncio.run(
            search_wikipedia_term(
                "термин", "ru", transport=httpx.MockTransport(handler)
            )
        )


@pytest.mark.parametrize("language", ["tg", "hy", "uz", "kk", "av"])
def test_priority_language_source_lookup_reaches_matching_wiki(language, monkeypatch):
    monkeypatch.delenv("WIKIPEDIA_API_BASE_URL", raising=False)
    def handler(request):
        assert request.url.host == f"{language}.wikipedia.org"
        return httpx.Response(200, json={"query": {"pages": []}})

    result = asyncio.run(search_wikipedia_term(
        "construction", language, transport=httpx.MockTransport(handler)
    ))
    assert result is None
