from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

from mlb_betting_bot.clients.firecrawl import FirecrawlClient
from mlb_betting_bot.supplemental_context import (
    _resolved_source_url,
    collect_supplemental_context,
    corroborate_signals,
    extract_context_signals,
    validate_resolved_source_url,
    validate_source_url,
)


def test_source_allowlist_rejects_non_https_unknown_and_odds_pages() -> None:
    assert validate_source_url("http://www.mlb.com/news")
    assert validate_source_url("https://example.com/mlb")
    assert validate_source_url("https://www.espn.com/mlb/odds")
    assert validate_source_url("https://www.mlb.com/news") is None
    assert validate_source_url("https://www.cbssports.com/mlb/injuries/") is None


def test_resolved_crawler_url_must_remain_on_requested_reviewed_host() -> None:
    assert (
        validate_resolved_source_url(
            "https://www.mlb.com/news/test",
            "https://mlb.com/news/final",
        )
        is None
    )
    assert validate_resolved_source_url(
        "https://www.mlb.com/news/test",
        "https://www.espn.com/mlb/story/redirected",
    )
    assert validate_resolved_source_url(
        "https://www.mlb.com/news/test",
        None,
    )


def test_explicit_redirected_url_wins_over_allowlisted_original_url() -> None:
    payload = {
        "url": "https://www.mlb.com/news/test",
        "redirected_url": "https://attacker.invalid/content",
    }

    resolved = _resolved_source_url(payload)

    assert resolved == "https://attacker.invalid/content"
    assert validate_resolved_source_url("https://www.mlb.com/news/test", resolved)


def test_official_signal_is_eligible_and_two_media_sources_corroborate() -> None:
    timestamp = datetime(2026, 8, 17, 12, tzinfo=timezone.utc)
    official = extract_context_signals(
        "Shohei Ohtani will start as the probable pitcher.",
        source_url="https://www.mlb.com/news/test",
        provider="firecrawl_context",
        card_date=date(2026, 8, 17),
        content_hash="a",
        fetched_at=timestamp,
    )
    media_one = extract_context_signals(
        "Shohei Ohtani will start as the probable pitcher.",
        source_url="https://www.espn.com/mlb/story/test",
        provider="firecrawl_context",
        card_date=date(2026, 8, 17),
        content_hash="b",
        fetched_at=timestamp,
    )
    media_two = extract_context_signals(
        "Shohei Ohtani is the scheduled starter.",
        source_url="https://www.cbssports.com/mlb/news/test",
        provider="crawl4ai_context",
        card_date=date(2026, 8, 17),
        content_hash="c",
        fetched_at=timestamp,
    )

    records = corroborate_signals([*official, *media_one, *media_two])

    assert all(row["scoring_eligible"] for row in records)
    assert max(row["corroboration_count"] for row in records) == 3


def test_two_urls_on_one_media_domain_are_not_independent_corroboration() -> None:
    timestamp = datetime(2026, 8, 17, 12, tzinfo=timezone.utc)
    records = []
    for suffix in ("one", "two"):
        records.extend(
            extract_context_signals(
                "Shohei Ohtani will start as the probable pitcher.",
                source_url=f"https://www.espn.com/mlb/story/{suffix}",
                provider="firecrawl_context",
                card_date=date(2026, 8, 17),
                content_hash=suffix,
                fetched_at=timestamp,
            )
        )

    corroborated = corroborate_signals(records)

    assert all(row["corroboration_count"] == 1 for row in corroborated)
    assert all(row["scoring_eligible"] is False for row in corroborated)


def test_firecrawl_requests_main_content_and_url_cache(monkeypatch) -> None:
    captured = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _size=-1):
            return b'{"data":{"markdown":"ok"}}'

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        captured["url"] = request.full_url
        return Response()

    FirecrawlClient(
        "http://firecrawl",
        "v2",
        "token",
        opener=fake_urlopen,
    ).scrape("https://www.mlb.com/news")

    assert captured["url"] == "http://firecrawl/v2/scrape"
    assert captured["body"]["formats"] == ["markdown"]
    assert captured["body"]["onlyMainContent"] is True
    assert captured["body"]["storeInCache"] is True
    assert captured["body"]["maxAge"] == 3_600_000


def test_missing_firecrawl_key_uses_authenticated_crawl4ai(monkeypatch) -> None:
    created = {}

    class ProductionCrawl4AI(SuccessfulCrawler):
        def __init__(self, api_url, api_token):
            created["api_url"] = api_url
            created["api_token"] = api_token

    def unauthenticated_firecrawl(*args, **kwargs):
        raise AssertionError("Firecrawl must not be created without an API key")

    monkeypatch.setattr(
        "mlb_betting_bot.supplemental_context.FirecrawlClient",
        unauthenticated_firecrawl,
    )
    monkeypatch.setattr(
        "mlb_betting_bot.supplemental_context.Crawl4AIClient",
        ProductionCrawl4AI,
    )
    settings = SimpleNamespace(
        mlb_context_source_urls=("https://www.mlb.com/news/test",),
        firecrawl_api_url="http://127.0.0.1:3002",
        firecrawl_api_version="v2",
        firecrawl_api_key=None,
        crawl4ai_enabled=True,
        crawl4ai_api_url="http://127.0.0.1:11235",
        crawl4ai_api_token="crawl-token",
    )
    store = RecordingStore(existing_hash="")

    result = collect_supplemental_context(
        settings=settings,
        store=store,
        card_date=date(2026, 8, 17),
        as_of=datetime(2026, 8, 17, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "success"
    assert result["crawl4ai_fallback"] == 1
    assert result["signals"] == 1
    assert store.records[0]["provider"] == "crawl4ai_context"
    assert created == {
        "api_url": "http://127.0.0.1:11235",
        "api_token": "crawl-token",
    }


def test_production_crawlers_require_auth_before_any_request(monkeypatch) -> None:
    def unexpected_client(*args, **kwargs):
        raise AssertionError("an unauthenticated crawler client must not be created")

    monkeypatch.setattr(
        "mlb_betting_bot.supplemental_context.FirecrawlClient",
        unexpected_client,
    )
    monkeypatch.setattr(
        "mlb_betting_bot.supplemental_context.Crawl4AIClient",
        unexpected_client,
    )
    settings = SimpleNamespace(
        mlb_context_source_urls=("https://www.mlb.com/news/test",),
        firecrawl_api_url="http://127.0.0.1:3002",
        firecrawl_api_version="v2",
        firecrawl_api_key=None,
        crawl4ai_enabled=True,
        crawl4ai_api_url="http://127.0.0.1:11235",
        crawl4ai_api_token=None,
    )

    result = collect_supplemental_context(
        settings=settings,
        store=RecordingStore(existing_hash=""),
        card_date=date(2026, 8, 17),
    )

    assert result["status"] == "skipped_crawler_auth_required"
    assert result["attempted"] == 0


def test_firecrawl_failure_uses_crawl4ai_and_retains_provenance() -> None:
    store = RecordingStore(existing_hash="")
    settings = SimpleNamespace(
        mlb_context_source_urls=("https://www.mlb.com/news/test",),
        firecrawl_api_url="http://firecrawl",
        firecrawl_api_version="v2",
        firecrawl_api_key=None,
        crawl4ai_enabled=True,
        crawl4ai_api_url="http://crawl4ai",
        crawl4ai_api_token="token",
    )

    result = collect_supplemental_context(
        settings=settings,
        store=store,
        card_date=date(2026, 8, 17),
        firecrawl_client=FailingCrawler(),
        crawl4ai_client=SuccessfulCrawler(),
        as_of=datetime(2026, 8, 17, 12, tzinfo=timezone.utc),
    )

    assert result["crawl4ai_fallback"] == 1
    assert result["signals"] == 1
    assert store.records[0]["provider"] == "crawl4ai_context"
    assert store.raw_payloads[0][0] == "crawl4ai_context"


def test_unchanged_crawled_content_is_not_inserted_twice() -> None:
    markdown = "Shohei Ohtani will start as the probable pitcher."
    store = RecordingStore(existing_hash=hashlib.sha256(markdown.encode()).hexdigest())
    settings = SimpleNamespace(
        mlb_context_source_urls=("https://www.mlb.com/news/test",),
        firecrawl_api_url="http://firecrawl",
        firecrawl_api_version="v2",
        firecrawl_api_key=None,
        crawl4ai_enabled=False,
        crawl4ai_api_url="http://crawl4ai",
        crawl4ai_api_token=None,
    )

    result = collect_supplemental_context(
        settings=settings,
        store=store,
        card_date=date(2026, 8, 17),
        firecrawl_client=SuccessfulFirecrawl(markdown),
        as_of=datetime(2026, 8, 17, 12, tzinfo=timezone.utc),
    )

    assert result["unchanged"] == 1
    assert result["signals"] == 0
    assert store.records == []


class RecordingStore:
    def __init__(self, existing_hash):
        self.existing_hash = existing_hash
        self.records = []
        self.raw_payloads = []

    def latest_supplemental_content_hash(self, url):
        return self.existing_hash

    def insert_supplemental_context_signals(self, records):
        self.records = records
        return len(records)

    def insert_source_health_run(self, **kwargs):
        return 1

    def save_raw_payload(self, provider, endpoint, params, payload):
        self.raw_payloads.append((provider, endpoint, params, payload))
        return len(self.raw_payloads)


class FailingCrawler:
    def scrape(self, url):
        raise RuntimeError("render required")


class SuccessfulCrawler:
    def crawl(self, url):
        return {
            "results": [
                {
                    "url": url,
                    "markdown": "Shohei Ohtani will start as the probable pitcher.",
                }
            ]
        }


class SuccessfulFirecrawl:
    def __init__(self, markdown):
        self.markdown = markdown

    def scrape(self, url):
        return {
            "data": {
                "markdown": self.markdown,
                "metadata": {"sourceURL": url},
            }
        }
