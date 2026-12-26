# Twiggy Genie

Order food by talking: a commerce API, a remote MCP server, and Genie, a web agent that uses the same MCP tools.

**Live:** https://twiggy-genie-07zg.onrender.com · **MCP endpoint:** https://twiggy-genie-07zg.onrender.com/mcp · **Test token:** `POST https://twiggy-genie-07zg.onrender.com/api/eval/token` (see below). The free server sleeps when idle, so the first request can take a minute.

## Run it

Needs Python 3.11+ (developed on 3.13). On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1` and use `copy` instead of `cp`.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # set LLM_PROVIDER and its key (Gemini, Groq or OpenRouter)
python main.py              # http://localhost:8000
```

The database (SQLite) is created and seeded from `data/` on first start. The API and MCP server work without an LLM key; only Genie's chat needs one.

## Get a test token

```bash
curl -s -X POST http://localhost:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# {"token":"twg_..."}
```

Every call creates a fresh user. Signing up or logging in (`/api/signup`, `/api/login`) also returns a token. Tokens last 7 days.

## Connect an MCP client

Endpoint: `<base url>/mcp` (Streamable HTTP), header `Authorization: Bearer <token>`.

**MCP Inspector:** `npx @modelcontextprotocol/inspector`, choose *Streamable HTTP*, enter the URL and the header.

**Cursor** (`.cursor/mcp.json`):

```json
{"mcpServers": {"twiggy": {"url": "http://localhost:8000/mcp",
                           "headers": {"Authorization": "Bearer twg_..."}}}}
```

**Claude Desktop** (`claude_desktop_config.json`, through the `mcp-remote` bridge):

```json
{"mcpServers": {"twiggy": {"command": "npx",
  "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization: Bearer twg_..."]}}}
```

| Tool | Does |
|---|---|
| `search_restaurants` | Open restaurants in your city with safe matching dishes; filters for cuisine, diet, price, rating, ETA, spice |
| `get_menu` | Safe dishes of one restaurant, optionally listing blocked ones with reasons |
| `add_to_cart` | Add, set or remove (`mode="set", quantity=0`) |
| `view_cart` | Current cart, total, ETA, warnings |
| `preview_order` | Re-checks everything and issues a single-use confirmation id (5 minutes) |
| `place_order` | Needs that id |
| `track_order` / `cancel_order` | Cancel works while PLACED or ACCEPTED |

## REST API

`POST /api/signup`, `/api/login`, `/api/logout`, `/api/eval/token` · `GET|PUT /api/me` · `GET /api/restaurants?q&cuisine&veg&min_price&max_price&min_rating&max_eta` · `GET /api/restaurants/{id}/menu` · `GET|POST|DELETE /api/cart` · `POST /api/orders/preview` · `GET|POST /api/orders` · `POST /api/orders/{id}/cancel` · `GET /api/orders/stream` (SSE) · `POST /api/chat` (SSE) · `GET|POST /api/group` · `GET|POST /api/group/{link}`

## Rules worth knowing

- **ETA** = prep time + straight-line distance at 20 km/h. The address defaults to the city centre unless `lat`/`lng` are set on the profile.
- **Budget:** a limit stated in a request ("under ₹300") is a hard cap. The profile's default budget only warns.
- **Totals** are item prices only (no fees or taxes).
- **Closed restaurants:** those marked `is_open: false` never take orders. Opening hours (IST) are also enforced by default; the live demo sets `ENFORCE_HOURS=false` so it can be tested at any time.

## Tests and evals

```bash
pytest                              # offline: MCP contract, guardrails, agent consent (scripted model)
python -m evals.run                      # all 40 intents against your LLM
python -m evals.run --limit 25 --pause 60   # fits a free tier's per-minute limit
python -m evals.run --ids 2,9,13         # re-run chosen intents
```

The eval creates a user per intent, chats through `/api/chat`, answers "yes" to previews, and judges the resulting orders against the dataset. It always runs with `ENFORCE_HOURS=false`.

**Unfulfillable intents.** Some intents ask for food that no open restaurant in that city sells (for example, biryani is only on menus in Hyderabad, Chennai and Mumbai, so "10 paneer biryanis" in Pune cannot be ordered). These are listed separately and pass if Genie replies and breaks no rule, which is a weaker check.

**Limits of the judge.** It checks outcomes (items, totals, consent, whether a question was asked), not how good the reply or the alternative was. A run writes the full traces to `evals/results.json` (kept out of git).

### What the first run changed

The first run (`openai/gpt-oss-120b` on Groq, 25 intents) passed 19. In the failures shown, Genie asked a follow-up question (which cuisine, which type) or paused to offer more, instead of going to a preview, often in Hinglish although the message was in English. The prompt now says that a meal, diet, allergy or price is enough to act, to preview right after adding, and to reply in English by default. The seven intents that had failed (2, 9, 13, 14, 16, 21, 23) passed when re-run. The full run below used the smaller `gpt-oss-20b`, so it is not directly comparable with the first run.

### Results

<!-- eval:start -->
Run on 2026-12-26 with `openai/gpt-oss-20b` over 25 intents.

| Metric | Value |
|---|---|
| Task success | 22/25 (88%) |
| Constraint violations | 0 |
| Average tool calls | 3.5 |
| Latency median / p95 | 3.2s / 22.8s |
| Tokens in / out | 132226 / 18186 |
| Cost | $0.0290 total, $0.00116 per intent |

6 intents ask for something no open restaurant in that city sells under those constraints (ids: 3, 5, 12, 15, 19, 20). They pass if Genie replies and breaks no rule. Of the other 19 intents, 16 passed.

Failures:

- #4 "something nice": did not ask a clarifying question
- #8 "chicken biryani for two": no order completed; Genie fell back to "Sorry, I didn't get that"
- #13 "a dessert under 150": no order completed; Genie asked to raise the budget

Notes: this run used the smaller model because the free daily limit of `gpt-oss-120b` was close to used up. Cost uses Groq's listed price for `gpt-oss-20b` ($0.17 / $0.36 per 1M tokens in / out). The slowest latencies may include waiting on the free tier's rate limit.
<!-- eval:end -->

## Deploy

On Render: *New → Web Service*, pick the repo, language *Docker*, and set `LLM_PROVIDER`, its key (for example `GROQ_API_KEY`) and `PUBLIC_URL`. `render.yaml` offers the same as a Blueprint. Run a single instance: chat sessions are held in memory and SQLite is a local file, so both reset on redeploy. Free instances sleep when idle, so the first request can be slow.

## Extras

**Group orders:** with a dish in the cart, *Invite friends* gives a link that lasts an hour. Friends pick their diet and allergies, see only dishes safe for them and the host, and add to the shared cart. Only the host can order.

**Time of day:** the greeting suggests breakfast, lunch, snack, dinner or late-night ideas (IST).

Streaming replies with a tool trace, live order tracking over SSE, suggestions from past orders, voice input and read-aloud (browser speech APIs; input needs Chrome or Edge), Hinglish limits and consent ("peanut nahi", "300 ke andar", "haan").

Design notes: [ARCHITECTURE.md](ARCHITECTURE.md).