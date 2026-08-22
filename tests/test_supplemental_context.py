from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

from mlb_betting_bot.clients.firecrawl import FirecrawlClient
from mlb_betting_bot.supplemental_context import (
    collect_supplemental_context,
    corroborate_signals,
    extract_context_signals,
    validate_source_url,
)


def test_source_allowlist_rejects_non_https_unknown_and_odds_pages() -> None:
    assert validate_source_url("http://www.mlb.com/news")
    assert validate_source_url("https://example.com/mlb")
    assert validate_source_url("https://www.espn.com/mlb/odds")
    assert validate_source_url("https://www.mlb.com/news") is None
    assert validate_source_url("https://www.cbssports.com/mlb/injuries/") is None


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


def test_firecrawl_requests_main_content_and_url_cache(monkeypatch) -> None:
    captured = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"data":{"markdown":"ok"}}'

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        captured["url"] = request.full_url
        return Response()

    monkeypatch.setattr("mlb_betting_bot.clients.firecrawl.urlopen", fake_urlopen)

    FirecrawlClient("http://firecrawl", "v2", "token").scrape("https://www.mlb.com/news")

    assert captured["url"] == "http://firecrawl/v2/scrape"
    assert captured["body"]["formats"] == ["markdown"]
    assert captured["body"]["onlyMainContent"] is True
    assert captured["body"]["storeInCache"] is True
    assert captured["body"]["maxAge"] == 3_600_000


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
        return {"results": [{"markdown": "Shohei Ohtani will start as the probable pitcher."}]}


class SuccessfulFirecrawl:
    def __init__(self, markdown):
        self.markdown = markdown

    def scrape(self, url):
        return {"data": {"markdown": self.markdown}}
