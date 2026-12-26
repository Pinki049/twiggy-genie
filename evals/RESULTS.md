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