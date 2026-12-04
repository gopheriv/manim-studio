# What Manim Studio sends to an AI provider

AI is a separate release gate and is **disabled for the invite-only pilot**. It stays off while `OPENAI_API_KEY` is
unset. This page describes what the code sends once an operator enables it (`services/api/app/ai.py`). Every request
goes to the configured Responses API endpoint with `store: false`.

| Feature | Endpoint (API route) | Sent to the provider |
| --- | --- | --- |
| Generate graph / proposal | `/api/ai/generate-graph`, `/api/ai/proposals` | Your prompt; the allowed block catalog; retrieved catalog and documentation evidence; the current scene's nodes and timeline |
| Repair graph | `/api/ai/repair-graph`, `/repair-candidate` | Your repair request; validation issues; the editable scope; the catalog; evidence; the current graph and timeline |
| Storyboard (Create animation) | `/api/ai/pipeline-runs` | Your prompt; the catalog; evidence; scene settings. Each beat then makes a generate request as above. |
| Explain block | `/api/ai/explain-node` | Your question; the block's public definition; its current parameter values; evidence |
| Vision review | `/api/renders/{id}/vision-review` (opt-in) | Up to **4 PNG frames** sampled from your rendered MP4, sent as images, plus the frame times and layout findings |
| Token counting | provider `/responses/input_tokens` | The same input as the request it prices, before the request is made |
| Dense retrieval (optional) | embeddings, if Qdrant is configured | Public catalog and documentation text only. Hosted mode never indexes saved templates. |

Not sent: passwords, session tokens, other accounts' data, uploaded asset bytes, usernames, or MP4s other than the
sampled frames above.

## Spend controls

- **Per account:** `MANIM_STUDIO_ACCOUNT_AI_CALLS_PER_DAY` (default 100) and `MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY`
  (default 1 USD). The maximum charge is reserved before each call. It is settled to actual usage when the provider
  reports it, and the reservation is kept when the outcome is uncertain.
- **Billing model:** `MANIM_STUDIO_ACCOUNT_BILLING_MODEL` must match the model in use. Fallback models with another
  billing name are refused.
- Before enabling AI, confirm provider access and budget. Then run the sine limit, derivative and area lessons
  through review and verified export, recording completion, latency and cost. These are listed as open release gates.
