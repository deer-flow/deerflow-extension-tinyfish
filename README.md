# deerflow-extension-tinyfish

DeerFlow `web_search` and `web_fetch` tools backed by
[TinyFish Search](https://docs.tinyfish.ai/tinysearch/api/search) and
[TinyFish Fetch](https://docs.tinyfish.ai/tinyfetch/api/fetch). They are selected
with `use:` in `config.yaml`, the same way as the bundled community providers,
so research runs get search results and full page text from one key.

## Install and configure

From the DeerFlow repository root:

```bash
make extension-install SOURCE="deerflow-extension-tinyfish==0.1.0"
```

Set `TINYFISH_API_KEY` in the Gateway process environment (or its Docker
container environment). Keys are at https://agent.tinyfish.ai/api-keys.
Then replace the active `web_search` and `web_fetch` entries in `config.yaml`:

```yaml
tools:
  - name: web_search
    group: web
    use: deerflow_extension_tinyfish.tools:web_search_tool
    max_results: 5
    # api_key: $TINYFISH_API_KEY   # Optional if the env var is set
    # include_domains: []          # Optional; omit or [] for no restriction
    # exclude_domains: []

  - name: web_fetch
    group: web
    use: deerflow_extension_tinyfish.tools:web_fetch_tool
    # max_chars: 4096              # Page text returned to the model
    # api_key: $TINYFISH_API_KEY
```

Restart Gateway after installing or changing the configuration. Do not write
a literal key into `config.yaml`; use the `$TINYFISH_API_KEY` form.

## What the tools do

`web_search(query, max_results=None, time_range=None)` sends
`GET https://api.search.tinyfish.ai` and returns a JSON list of
`{title, url, snippet}`, like the Tavily and You.com providers.

- `max_results` from the call wins over the configured value; both go through
  the shared `coerce_max_results`, and the list is trimmed to that count.
- `time_range` (`day`, `week`, `month`, `year`) maps to TinyFish's
  `recency_minutes` (1440, 10080, 43200, 525600).
- `include_domains` and `exclude_domains` are deployment-only settings, sent as
  comma-separated lists. An empty list means no restriction of that kind.
- Result URLs go through `url_safety.safe_public_result_url`.
- Failures return `{"error": ..., "query": ...}`. HTTP 401 names the key,
  402 says to check the TinyFish account, 429 says to retry later.

`web_fetch(url)` sends one URL to `POST https://api.fetch.tinyfish.ai` with
`format: markdown` and returns `# <title>` followed by the page text, truncated
to `max_chars` (default 4096, as in the bundled fetch tools). Fetch reports a
page it could not read in `errors[]` with HTTP 200; that becomes
`Error: TinyFish Fetch could not read the page: <code>`, never the raw payload.

Requests carry `X-TF-Client-Name: deerflow` so TinyFish can tell DeerFlow
traffic apart. Queries, URLs, keys and payload values are kept out of logs.

## Development

Run the offline tests in a DeerFlow environment with this package installed:

```bash
cd /path/to/deer-flow
uv build ../deerflow-extension-tinyfish --wheel --out-dir dist
uv pip install --python backend/.venv/bin/python dist/*.whl
cd ../deerflow-extension-tinyfish
uv run --project ../deer-flow/backend --no-sync python -m pytest -q tests
```

The tests drive the real tools and a real `httpx.AsyncClient` through an
offline `httpx.MockTransport`; no network or key is needed.
