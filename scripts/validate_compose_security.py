#!/usr/bin/env python3
"""Validate a rendered Compose document without printing expanded environment values."""

from __future__ import annotations

import json
import sys
from typing import Any


def validate(config: dict[str, Any]) -> None:
    services = config.get("services") or {}
    required = {
        "postgres",
        "migrate",
        "worker",
        "scheduler",
        "nfl-scheduler",
        "nfl-polymarket-scheduler",
        "nfl-paper-card-scheduler",
        "nfl-paper-settlement-scheduler",
        "nflverse-scheduler",
        "crawl4ai",
    }
    missing = sorted(required - set(services))
    if missing:
        raise ValueError("Missing required services: " + ", ".join(missing))

    _loopback_port(services["postgres"], 5432)
    _loopback_port(services["worker"], 8000)
    _loopback_port(services["crawl4ai"], 11235)

    for name in (
        "migrate",
        "worker",
        "scheduler",
        "nfl-scheduler",
        "nfl-polymarket-scheduler",
        "nfl-paper-card-scheduler",
        "nfl-paper-settlement-scheduler",
        "nflverse-scheduler",
        "crawl4ai",
    ):
        service = services[name]
        _require(service.get("read_only") is True, f"{name} root filesystem is not read-only")
        _require("ALL" in (service.get("cap_drop") or []), f"{name} does not drop all caps")
        _require(
            "no-new-privileges:true" in (service.get("security_opt") or []),
            f"{name} allows privilege escalation",
        )
        _require(int(service.get("pids_limit") or 0) > 0, f"{name} lacks a process limit")
        _require(int(service.get("mem_limit") or 0) > 0, f"{name} lacks a memory limit")

    for name in (
        "postgres",
        "worker",
        "scheduler",
        "nfl-scheduler",
        "nfl-polymarket-scheduler",
        "nfl-paper-card-scheduler",
        "nfl-paper-settlement-scheduler",
        "nflverse-scheduler",
        "crawl4ai",
    ):
        _require(services[name].get("healthcheck"), f"{name} lacks a health check")

    _require(
        services["crawl4ai"].get("profiles") == ["supplemental-crawler"],
        "crawl4ai must remain behind its explicit profile",
    )
    _require(
        services["nfl-polymarket-scheduler"].get("profiles") == ["nfl-polymarket"],
        "NFL Polymarket scheduler must remain behind its explicit profile",
    )
    _require(
        services["nfl-paper-card-scheduler"].get("profiles") == ["nfl-paper"],
        "NFL paper-card scheduler must remain behind its explicit profile",
    )
    _require(
        services["nfl-paper-settlement-scheduler"].get("profiles") == ["nfl-paper"],
        "NFL paper-settlement scheduler must remain behind its explicit profile",
    )
    _require(
        set(services["worker"].get("networks") or {}) == {"default", "crawler"},
        "worker must bridge only the application and crawler networks",
    )
    _require(
        set(services["crawl4ai"].get("networks") or {}) == {"crawler"},
        "crawl4ai must be isolated from the application network",
    )
    for name in (
        "postgres",
        "migrate",
        "scheduler",
        "nfl-scheduler",
        "nfl-polymarket-scheduler",
        "nfl-paper-card-scheduler",
        "nfl-paper-settlement-scheduler",
        "nflverse-scheduler",
    ):
        _require(
            "crawler" not in (services[name].get("networks") or {}),
            f"{name} must not join the crawler network",
        )
    for name in ("postgres", "crawl4ai"):
        _require(
            "@sha256:" in str(services[name].get("image") or ""),
            f"{name} image is not digest-pinned",
        )
    _require("firecrawl" not in services, "Firecrawl must be externally managed and disabled")


def _loopback_port(service: dict[str, Any], target: int) -> None:
    ports = service.get("ports") or []
    match = next((row for row in ports if int(row.get("target") or 0) == target), None)
    _require(match is not None, f"port {target} is not published")
    _require(match.get("host_ip") == "127.0.0.1", f"port {target} is not loopback-only")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def main() -> None:
    validate(json.load(sys.stdin))
    print("Compose security policy validated.")


if __name__ == "__main__":
    main()
