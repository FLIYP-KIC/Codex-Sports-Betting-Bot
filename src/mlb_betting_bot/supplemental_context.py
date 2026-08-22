from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from mlb_betting_bot.clients.crawl4ai import Crawl4AIClient
from mlb_betting_bot.clients.firecrawl import FirecrawlClient


ALLOWED_DOMAINS = ("mlb.com", "espn.com", "cbssports.com")
SPORTSBOOK_TOKENS = ("sportsbook", "betting odds", "sports betting", "/odds")
SIGNAL_PATTERNS = {
    "injury": re.compile(r"\b(injur(?:y|ed)|il|disabled list|day-to-day|out|questionable)\b", re.I),
    "lineup": re.compile(r"\b(lineup|batting order|batting leadoff|starting at)\b", re.I),
    "probable_pitcher": re.compile(r"\b(probable pitcher|scheduled starter|will start|starting pitcher)\b", re.I),
    "availability": re.compile(r"\b(available|unavailable|activated|recalled|optioned|resting)\b", re.I),
}
SUBJECT_PATTERN = re.compile(r"\b([A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?\s+[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?)\b")


def collect_supplemental_context(
    *,
    settings,
    store,
    card_date: date,
    firecrawl_client: FirecrawlClient | None = None,
    crawl4ai_client: Crawl4AIClient | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    timestamp = _aware(as_of or datetime.now(timezone.utc))
    urls = list(settings.mlb_context_source_urls)
    result: dict[str, Any] = {
        "configured_urls": len(urls),
        "attempted": 0,
        "firecrawl_success": 0,
        "crawl4ai_fallback": 0,
        "unchanged": 0,
        "rejected": [],
        "errors": [],
        "signals": 0,
        "scoring_eligible": 0,
    }
    if not urls:
        return {**result, "status": "skipped_no_sources"}
    firecrawl = firecrawl_client
    firecrawl_api_key = getattr(settings, "firecrawl_api_key", None)
    if firecrawl is None and firecrawl_api_key:
        firecrawl = FirecrawlClient(
            settings.firecrawl_api_url,
            settings.firecrawl_api_version,
            firecrawl_api_key,
        )
    crawl4ai = crawl4ai_client
    crawl4ai_api_token = getattr(settings, "crawl4ai_api_token", None)
    if (
        crawl4ai is None
        and getattr(settings, "crawl4ai_enabled", False)
        and crawl4ai_api_token
    ):
        crawl4ai = Crawl4AIClient(settings.crawl4ai_api_url, crawl4ai_api_token)
    if firecrawl is None and crawl4ai is None:
        return {**result, "status": "skipped_crawler_auth_required"}
    extracted: list[dict[str, Any]] = []
    for url in urls:
        rejection = validate_source_url(url)
        if rejection:
            result["rejected"].append({"url": url, "reason": rejection})
            continue
        result["attempted"] += 1
        if firecrawl is None:
            provider = "crawl4ai_context"
            try:
                payload = crawl4ai.crawl(url)
                markdown = _markdown(payload)
                if not markdown:
                    raise ValueError("Crawl4AI returned no markdown")
                result["crawl4ai_fallback"] += 1
            except Exception as crawl_error:  # noqa: BLE001 - crawler boundary
                result["errors"].append(
                    {"url": url, "provider": provider, "error": _error(crawl_error)}
                )
                continue
        else:
            provider = "firecrawl_context"
            try:
                payload = firecrawl.scrape(url)
                markdown = _markdown(payload)
                if not markdown:
                    raise ValueError("Firecrawl returned no markdown")
                result["firecrawl_success"] += 1
            except Exception as firecrawl_error:  # noqa: BLE001 - crawler boundary
                if not crawl4ai:
                    result["errors"].append(
                        {"url": url, "provider": provider, "error": _error(firecrawl_error)}
                    )
                    continue
                provider = "crawl4ai_context"
                try:
                    payload = crawl4ai.crawl(url)
                    markdown = _markdown(payload)
                    if not markdown:
                        raise ValueError("Crawl4AI returned no markdown")
                    result["crawl4ai_fallback"] += 1
                except Exception as crawl_error:  # noqa: BLE001 - crawler boundary
                    result["errors"].append(
                        {"url": url, "provider": provider, "error": _error(crawl_error)}
                    )
                    continue
        resolved_url = _resolved_source_url(payload)
        redirect_rejection = validate_resolved_source_url(url, resolved_url)
        if redirect_rejection:
            result["rejected"].append(
                {
                    "url": url,
                    "resolved_url": resolved_url,
                    "reason": redirect_rejection,
                }
            )
            continue
        content_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        if hasattr(store, "save_raw_payload"):
            store.save_raw_payload(
                provider,
                "/v2/scrape" if provider == "firecrawl_context" else "/crawl",
                {
                    "url": url,
                    "resolved_url": resolved_url,
                    "content_hash": content_hash,
                },
                payload,
            )
        if store.latest_supplemental_content_hash(url) == content_hash:
            result["unchanged"] += 1
            continue
        extracted.extend(
            extract_context_signals(
                markdown,
                source_url=str(resolved_url),
                provider=provider,
                card_date=card_date,
                content_hash=content_hash,
                fetched_at=timestamp,
            )
        )
    records = corroborate_signals(extracted)
    inserted = store.insert_supplemental_context_signals(records) if records else 0
    result["signals"] = inserted
    result["scoring_eligible"] = sum(bool(row["scoring_eligible"]) for row in records)
    result["review_flags"] = (
        ["unconfirmed_scraped_context"]
        if any(not row["scoring_eligible"] for row in records)
        else []
    )
    result["status"] = "partial" if result["errors"] or result["rejected"] else "success"
    store.insert_source_health_run(
        source="supplemental_crawlers",
        category="supplemental_context",
        status=result["status"],
        metrics={key: value for key, value in result.items() if key != "errors"},
        error="; ".join(row["error"] for row in result["errors"][:3]) or None,
    )
    return result


def validate_source_url(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        return "only public HTTPS sources are allowed"
    if not any(host == domain or host.endswith(f".{domain}") for domain in ALLOWED_DOMAINS):
        return "domain is not on the reviewed MLB context allowlist"
    lowered = f"{parsed.path} {parsed.query}".lower()
    if any(token in lowered for token in SPORTSBOOK_TOKENS):
        return "sportsbook and odds pages are not allowed"
    if parsed.username or parsed.password:
        return "authenticated URLs are not allowed"
    return None


def validate_resolved_source_url(requested_url: str, resolved_url: str | None) -> str | None:
    if not resolved_url:
        return "crawler did not report the final source URL"
    rejection = validate_source_url(resolved_url)
    if rejection:
        return f"resolved source rejected: {rejection}"
    requested_host = _normalized_host(requested_url)
    resolved_host = _normalized_host(resolved_url)
    if requested_host != resolved_host:
        return "crawler final host differs from the reviewed requested host"
    return None


def extract_context_signals(
    markdown: str,
    *,
    source_url: str,
    provider: str,
    card_date: date,
    content_hash: str,
    fetched_at: datetime,
) -> list[dict[str, Any]]:
    host = (urlparse(source_url).hostname or "").lower()
    source_class = "official" if host == "mlb.com" or host.endswith(".mlb.com") else "media"
    confidence = 0.95 if source_class == "official" else 0.55
    records = []
    for line in markdown.splitlines():
        text = re.sub(r"[#*_`>\[\]()]", " ", line).strip()
        if len(text) < 12 or len(text) > 500:
            continue
        subject_match = SUBJECT_PATTERN.search(text)
        if not subject_match:
            continue
        for signal_type, pattern in SIGNAL_PATTERNS.items():
            if not pattern.search(text):
                continue
            subject = subject_match.group(1)
            fingerprint = _fingerprint(
                source_url, content_hash, signal_type, subject.lower(), text.lower()
            )
            records.append(
                {
                    "game_date": card_date,
                    "mlb_game_pk": None,
                    "signal_type": signal_type,
                    "subject": subject,
                    "signal_value": text,
                    "provider": provider,
                    "source_url": source_url,
                    "source_class": source_class,
                    "confidence": confidence,
                    "corroboration_count": 1,
                    "scoring_eligible": source_class == "official",
                    "effective_at": fetched_at,
                    "expires_at": fetched_at + timedelta(hours=12),
                    "content_hash": content_hash,
                    "metadata": {"extraction": "deterministic_keyword_v1"},
                    "fetched_at": fetched_at,
                    "signal_fingerprint": fingerprint,
                }
            )
            break
    return records


def corroborate_signals(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sources = Counter(
        (
            row["signal_type"],
            row["subject"].lower(),
            _normalized_host(row["source_url"]),
        )
        for row in records
    )
    corroboration = Counter()
    for signal_type, subject, _source_host in sources:
        corroboration[(signal_type, subject)] += 1
    result = []
    for row in records:
        count = corroboration[(row["signal_type"], row["subject"].lower())]
        updated = dict(row)
        updated["corroboration_count"] = count
        updated["scoring_eligible"] = row["source_class"] == "official" or count >= 2
        if count >= 2 and row["source_class"] != "official":
            updated["confidence"] = 0.75
        result.append(updated)
    return result


def _markdown(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    markdown = data.get("markdown") if isinstance(data, dict) else None
    if isinstance(markdown, str):
        return markdown
    results = payload.get("results") or []
    if results and isinstance(results[0], dict):
        value = results[0].get("markdown") or results[0].get("cleaned_html")
        return value if isinstance(value, str) else ""
    return ""


def _resolved_source_url(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    candidates: list[Any] = [payload.get("redirected_url"), payload.get("url")]
    data = payload.get("data")
    if isinstance(data, dict):
        candidates.extend((data.get("redirected_url"), data.get("url")))
        metadata = data.get("metadata")
        if isinstance(metadata, dict):
            candidates.extend(
                (
                    metadata.get("redirected_url"),
                    metadata.get("url"),
                    metadata.get("sourceURL"),
                    metadata.get("sourceUrl"),
                )
            )
    results = payload.get("results")
    if isinstance(results, list) and results and isinstance(results[0], dict):
        candidates.extend((results[0].get("redirected_url"), results[0].get("url")))
    return next((value for value in candidates if isinstance(value, str) and value), None)


def _normalized_host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:300]}"
