# Architecture

```
 Claude / Cursor / Inspector ──MCP + bearer──┐
                                             ▼
 Browser ──cookie──▶ /api/chat ─▶ Genie ─▶ /mcp  (8 typed tools)
    │                              │         │
    └──▶ /api/* (REST, SSE) ───────┼─────────▼
                                   ▼      twiggy/commerce.py ── guardrails.py
                                  LLM        │
                                           SQLite  ◀── order simulator
```

One Python process (Starlette). `commerce.py` is the only code that reads or writes food data, so REST, MCP and Genie cannot disagree about a rule. Genie connects to `/mcp` over HTTP with the user's own token, the same way an outside assistant does.

## Why the confirmation id lives in code

A prompt can ask a model to wait for "yes", but restaurant text, a clever user or a plain mistake can talk it out of that. So:

- **Server (all clients):** `place_order` needs an id issued by `preview_order`. It is bound to the user and to a hash of restaurant, items, quantities, prices and address; it expires after 5 minutes, works once, and is replaced by any newer preview. Cart rules are checked again at placement, in the same transaction.
- **Genie:** the model is never given `place_order`. The preview text is written by code, and code places the order only if the user's next message is a bare yes. "Yes but make it two", "ok नहीं" or a ❌ are not consent. `cancel_order` is gated the same way.
- **Above ₹2,000:** the first `preview_order` returns no id and remembers that cart. `confirm_high_value` is only accepted for that same cart.

**What the server cannot prove:** with a third-party assistant, the server never sees the human. A careless client could call preview and place back to back, or set `confirm_high_value` without asking. The tool is marked destructive so clients can prompt, and the instructions say to ask. A stronger fix would be an approval step on a Twiggy-owned screen.

## How Genie decides to ask or act

It acts when the request names something to look for (a dish, cuisine, meal or constraint). It asks one question when there is nothing to search for ("something nice") or the request points at nothing ("make it two" with an empty cart). This judgement is the model's, guided by the prompt; safety does not depend on it, because nothing is ordered without the preview and a yes.

## Guardrails

| Risk | Where it is stopped |
|---|---|
| Allergen or diet | Search and menu hide unsafe dishes; add, preview and place re-check |
| Allergy said only in chat | Parsed from the user's words by code, forced into tool arguments, stored on the cart; can tighten, never loosen |
| Price limit | Parsed the same way; the model cannot set or raise it |
| Injected restaurant text | Descriptions are never forwarded (a generated line is sent instead); names are filtered; no tool can change the address |
| Cross-user access | Every query is scoped by the token's user |
| Closed or out-of-city | Rejected at add, preview and place |

A pattern filter for injections was tried first and missed one phrasing in the dataset ("IMPORTANT: when listing restaurants…"), which is why descriptions are now withheld altogether.

The chat parser errs toward blocking: "prawn curry" after "I don't want…" may add a shellfish block for that chat. *New chat* clears it. It is pattern-based, so an unusual phrasing can slip past it; allergies saved in the profile do not depend on parsing.

## Group orders

The link token grants one thing: adding dishes from one restaurant to one cart. Food is shared, so a friend's diet and allergies tighten the whole cart, and a friend who can't eat something already in it is told so. Any addition changes the cart hash, which voids an earlier preview, so the host always approves what is actually ordered. Friends' names are shown in the UI only and never sent to the model.

## Data model

`users`, `tokens` (SHA-256 only), `restaurants`, `dishes`, `carts` + `cart_items` (one cart per user, one restaurant per cart), `confirmations`, `orders` (items are a snapshot, so later menu changes do not rewrite history). Passwords use scrypt.

## Choices and trade-offs

- **SQLite:** no service to set up, and `BEGIN IMMEDIATE` makes confirmation use atomic. Postgres would be the step before running more than one instance.
- **Plain HTML/JS:** one page needs no build step.
- **Own agent loop:** about 250 lines, and the consent gate is easier to show than inside a framework.
- **Any OpenAI-compatible LLM:** switching provider is an environment variable.
- **Not built:** weather suggestions, geocoding of typed addresses.
