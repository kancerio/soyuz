"""Source lookup for construction terminology using Wikimedia's MediaWiki API."""

from __future__ import annotations

import html
import os
from typing import Any
from urllib.parse import quote

import httpx

from .llm_provider import LLMProviderError, LLMProviderTimeout, ProviderUnavailableError


async def search_wikipedia_term(
    term: str,
    source_language: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str] | None:
    """Return one source-backed page summary, or None when no article matches."""

    language = source_language.lower()
    if language not in {
        "ru", "en", "de", "fr", "es", "zh", "ar", "pt", "it", "nl", "pl",
        "uk", "tr", "ja", "ko", "hi", "fa", "sv", "da", "no", "fi", "cs",
        "el", "he", "id", "vi", "th",
    }:
        raise LLMProviderError("Unsupported Wikipedia source language")

    api_url = os.getenv(
        "WIKIPEDIA_API_BASE_URL", f"https://{language}.wikipedia.org/w/api.php"
    ).rstrip("/")
    # Wikimedia can reject generic or non-contactable agents. The public
    # repository URL is the operator contact required by its API policy.
    user_agent = (
        "SoyuzMessengerBot/0.3 "
        "(https://github.com/kancerio/soyuz; construction-term references)"
    )
    headers = {
        "Accept": "application/json",
        "User-Agent": user_agent,
        "Api-User-Agent": user_agent,
    }
    try:
        timeout = float(os.getenv("CONSTRUCTION_REFERENCE_TIMEOUT_SECONDS", "8"))
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            response = await client.get(
                api_url,
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": term,
                    "gsrlimit": 1,
                    "prop": "extracts",
                    "exintro": 1,
                    "explaintext": 1,
                    "exchars": 1200,
                    "format": "json",
                    "formatversion": 2,
                },
                headers=headers,
            )
    except httpx.TimeoutException as exc:
        raise LLMProviderTimeout("Construction reference search timed out") from exc
    except httpx.ConnectError as exc:
        raise ProviderUnavailableError(
            "Construction reference search is unavailable"
        ) from exc
    except httpx.HTTPError as exc:
        raise LLMProviderError("Construction reference search failed") from exc

    if response.status_code == 404:
        return None
    if response.status_code in {429, 502, 503, 504}:
        raise ProviderUnavailableError(
            f"Construction reference search returned HTTP {response.status_code}"
        )
    if response.is_error:
        raise LLMProviderError(
            f"Construction reference search returned HTTP {response.status_code}"
        )

    try:
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Expected an object")
        if payload.get("error"):
            raise LLMProviderError("Construction reference search returned an API error")
        query: Any = payload.get("query", {})
        pages: Any = query.get("pages", []) if isinstance(query, dict) else []
    except (ValueError, AttributeError) as exc:
        raise LLMProviderError("Construction reference search returned invalid data") from exc
    if not isinstance(pages, list) or not pages:
        return None

    page = pages[0]
    if not isinstance(page, dict):
        return None
    title = page.get("title")
    extract = page.get("extract")
    if not isinstance(title, str) or not isinstance(extract, str):
        return None
    extract = html.unescape(extract).strip()[:1200]
    if not extract:
        return None

    page_key = quote(title.replace(" ", "_"), safe="()_/-")
    return {
        "title": title.strip(),
        "url": f"https://{language}.wikipedia.org/wiki/{page_key}",
        "extract": extract,
        "language": language,
    }
