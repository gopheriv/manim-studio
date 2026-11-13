# ADR-011 Model gateway and optional distributed inference

**Status** Accepted for the provider boundary. Distributed serving (llm-d or vLLM replicas) is deferred until a measured workload requires it.

## Context and problem

Graph generation, compiler repair, node explanation, and vision review call language models. The compiler, validators, renderer, and visual checks must stay independent of which model or serving topology answers those calls, and the application must work without any model.

## Decision

`services/api/app/ai.py` defines the `GraphGenerationProvider` protocol (`generate` and `repair`) and a shared structured-output contract: every request carries a strict JSON Schema whose component enum is limited to the retrieved, registered IDs, and every response is validated with Pydantic before the compiler sees it. Three adapters implement it:

| Adapter | Selection | Transport |
| --- | --- | --- |
| `OpenAIResponsesProvider` | `MANIM_STUDIO_LLM_PROVIDER=openai` | Responses API at `MANIM_STUDIO_OPENAI_BASE_URL` with `store: false` |
| `CodexCliProvider` | `codex` | Local `codex exec` in an empty read-only workspace |
| `OllamaProvider` | `ollama` | Local Ollama chat API with a JSON Schema `format` |

`MANIM_STUDIO_OPENAI_BASE_URL` lets the OpenAI adapter target any server that implements the Responses API with strict JSON Schema output. That includes a single vLLM server or an llm-d gateway in front of vLLM replicas. Nothing above the adapter knows the serving topology. Vision review selects its own provider and model (`MANIM_STUDIO_VISION_PROVIDER`, `MANIM_STUDIO_VISION_MODEL`), so a deployment can route image tasks to a vision-capable model without changing text generation.

Each request puts the stable developer instructions first and the variable material (retrieved candidates, evidence, current scene, request) in the following message. Within that message the user request currently comes before the registry context. Moving it last could improve shared-prefix reuse. That change has not been measured, so it is not made here.

Proposal runs enforce output-token and, for OpenAI Responses, model-cost budgets outside the provider. Provider telemetry records token counts only. [Budget API](../API.md#versioned-scene-and-proposal-endpoints)

## Alternatives

- **One hardcoded provider.** Rejected because offline and local operation must remain possible.
- **A routing layer that picks a model per task now.** Deferred. There is one text task family and one vision task, and per-task selection already exists for vision. A router needs measured latency, cost, and quality data per model first.
- **Deploy llm-d or multiple vLLM replicas.** Deferred. The specification's adoption criteria (multiple replicas, frequent long shared prefixes, GPU bottlenecks, concurrent demand) have not been observed. This host has no GPU inference server.

## Consequences and failure modes

- Model output never reaches the compiler unvalidated, so an adapter or server that ignores the schema produces `ProviderUnavailable` or a rejected proposal, not an executed operation.
- A Responses-compatible server that lacks strict JSON Schema support fails at the schema validation step.
- The Codex adapter uses the operator's Codex account. It must not be exposed to untrusted users ([Security](../SECURITY.md)).
- Prefix-cache sharing across tenants is a side channel. A multi-tenant gateway must isolate caches per tenant. Salting alone is not a security boundary.

## Verification

Backend tests exercise the OpenAI Responses and Ollama adapters at their HTTP boundary, including request formats, token accounting, and budget exhaustion. Live runs used the Codex CLI. [Generation](../RAG_PIPELINE.md#live-generation-evaluation) and [repair](../RAG_PIPELINE.md#compiler-repair-benchmark) benchmarks. No vLLM, llm-d, OpenAI API, or Ollama service was available on this host, so the compatible-endpoint path and the distributed-serving comparison (single vLLM, replicas with ordinary load balancing, llm-d routing) are unmeasured.

## Migration and rollback

Adding an adapter means implementing the protocol and registering it in `configured_provider`. Switching providers is an environment change and needs no data migration. Proposal runs record the provider and model for each run.
