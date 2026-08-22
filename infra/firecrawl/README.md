# Firecrawl connection policy

This repository consumes an existing Firecrawl service; it does not clone, pull,
build, tunnel, or start the upstream stack. The prior bootstrap path was removed
because it followed unpinned upstream HEAD and published the default unauthenticated
API on every host interface.

Before connecting Firecrawl, independently verify all of the following:

- the deployment is pinned to a reviewed release or immutable image digest;
- its API port is bound to `127.0.0.1` or an internal Docker network;
- database authentication is enabled and a dedicated API credential has been issued;
- default database, queue, and webhook credentials have been replaced;
- redirects and outbound destinations are constrained to prevent SSRF;
- CPU, memory, process, filesystem, and log limits are configured;
- no Cloudflare Tunnel, ingress, or public port exposes the crawler.

Then set:

```dotenv
FIRECRAWL_API_URL=http://localhost:3002
FIRECRAWL_API_VERSION=v2
FIRECRAWL_API_KEY=<dedicated credential>
```

The worker uses `FIRECRAWL_DOCKER_API_URL` to reach a host-managed instance. It
skips Firecrawl when `FIRECRAWL_API_KEY` is blank. Keep sportsbook, authenticated,
paywalled, and robots-disallowed pages out of `MLB_CONTEXT_SOURCE_URLS`; the crawler
is limited to approved supplemental context such as official lineup and injury news.

The optional Crawl4AI profile also remains disabled by default. Version `0.9.2` is
past the Docker API security boundary introduced in `0.9.0`, but browser automation
still warrants container isolation. Do not enable it outside loopback until its
seccomp/user-namespace posture has been reviewed on the target host. The application
also rejects responses whose reported final URL leaves the requested reviewed host.
The optional service uses a dedicated bridge shared only with the worker and never
joins the Postgres application network; this is network isolation, not a claim that
Chromium itself is fully sandboxed.
