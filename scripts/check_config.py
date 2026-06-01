from __future__ import annotations

from mlb_betting_bot.config import load_settings
from mlb_betting_bot.data_sources import mlb_data_sources


def main() -> None:
    settings = load_settings()
    configured = set(settings.configured_providers())

    print(f"Timezone: {settings.timezone}")
    print(f"Starting bankroll setting: ${settings.bankroll:,.2f}")
    print(f"Data directory: {settings.data_dir}")
    print()
    print("Provider status:")

    for source in mlb_data_sources():
        if not source.auth_env:
            status = "available"
        else:
            status = "configured" if source.name in configured else "missing key"
        print(f"- {source.name}: {status}")


if __name__ == "__main__":
    main()

