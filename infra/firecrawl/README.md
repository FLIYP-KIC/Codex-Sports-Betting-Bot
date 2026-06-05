# Firecrawl Self-Host Setup

Firecrawl's official self-host stack is multi-service and changes over time, so
this project bootstraps the upstream repository instead of copying a partial
Compose file into this repo.

```bash
scripts/setup_firecrawl.sh
```

The script clones `https://github.com/firecrawl/firecrawl.git` into
`vendor/firecrawl`, prepares the upstream `.env`, and prints the Docker Compose
commands to run the stack. After it is running, set:

```dotenv
FIRECRAWL_API_URL=http://localhost:3002
FIRECRAWL_API_VERSION=v2
```

For self-hosted Firecrawl, API keys are optional unless you configure auth on the
instance. Keep sportsbook pages out of the v1 scrape source list; Firecrawl is
for supplemental context such as public news, lineup notes, and injury context.

