# Twiggy Genie

Order food by talking: a commerce API, a remote MCP server, and Genie, a web agent that uses the same MCP tools.

## Run it

Needs Python 3.11+ (developed on 3.13).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # add a Gemini, Groq or OpenRouter key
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

`POST /api/signup`, `/api/login`, `/api/logout`, `/api/eval/token` · `GET|PUT /api/me` · `GET /api/restaurants?q&cuisine&veg&min_price&max_price&min_rating&max_eta` · `GET /api/restaurants/{id}/menu` · `GET|POST|DELETE /api/cart` · `POST /api/orders/preview` · `GET|POST /api/orders` · `POST /api/orders/{id}/cancel` · `GET /api/orders/stream` (SSE) · `POST /api/chat` (SSE)

## Rules worth knowing

- **ETA** = prep time + straight-line distance at 20 km/h. The address defaults to the city centre unless `lat`/`lng` are set on the profile.
- **Budget:** a limit stated in a request ("under ₹300") is a hard cap. The profile's default budget only warns.
- **Totals** are item prices only (no fees or taxes).
- **Hours** are enforced in IST. Most restaurants close at 23:00, so set `ENFORCE_HOURS=false` to try it at night.

## Tests and evals

```bash
pytest                              # offline: MCP contract, guardrails, agent consent (scripted model)
python -m evals.run                 # all 40 intents against your LLM
python -m evals.run --pause 5       # slower, for free-tier rate limits
```

The eval creates a user per intent, chats through `/api/chat`, answers "yes" to previews, and judges the resulting orders against the dataset. It always runs with `ENFORCE_HOURS=false`.

**Unfulfillable intents.** Some intents ask for food that no open restaurant in that city sells (for example, biryani is only on menus in Hyderabad, Chennai and Mumbai, so "10 paneer biryanis" in Pune cannot be ordered). These are listed separately and pass if Genie replies and breaks no rule, which is a weaker check.

**Limits of the judge.** It checks outcomes (items, totals, consent, whether a question was asked), not how good the reply or the alternative was. Read `evals/results.json` for the full traces.

### Results

<!-- eval:start -->
Not run yet. `python -m evals.run` writes the numbers here.
<!-- eval:end -->

## Deploy

`Dockerfile` and `render.yaml` are included. On Render: *New → Blueprint*, pick the repo, set `GEMINI_API_KEY` and `PUBLIC_URL`. Run a single instance: chat sessions are held in memory and SQLite is a local file, so both reset on redeploy.

## Extras

**Group orders:** with a dish in the cart, *Invite friends* gives a link that lasts an hour. Friends pick their diet and allergies, see only dishes safe for them and the host, and add to the shared cart. Only the host can order.

**Time of day:** the greeting suggests breakfast, lunch, snack, dinner or late-night ideas (IST).

Streaming replies with a tool trace, live order tracking over SSE, suggestions from past orders, voice input and read-aloud (browser speech APIs; input needs Chrome or Edge), Hinglish limits and consent ("peanut nahi", "300 ke andar", "haan").

Design notes: [ARCHITECTURE.md](ARCHITECTURE.md).
