# Security and execution model

## Source trust

The API accepts normalized graph data. It rejects unknown component IDs, unknown parameters, incompatible handles, missing required inputs, dependency cycles, out-of-range values, unsafe function-expression syntax, and unsupported formula commands before compilation. The compiler emits source from fixed templates. The API does not accept custom Python source for execution.

Function plots allow arithmetic and calls to `sin`, `cos`, `tan`, `exp`, `log`, `sqrt`, and `abs`, parsed through a small AST allowlist. Formula text uses a restricted set of characters and LaTeX commands. Plain text is passed to Manim `Text`, not evaluated as Python.

AI requests go only to the configured provider. The OpenAI adapter sends stateless Responses requests with `store: false`; the Ollama adapter targets the configured Ollama server and does not send an API key. The optional Codex adapter invokes the local CLI in an empty temporary directory with a read-only sandbox and ephemeral session files; it leaves the Codex auth cache under CLI control. Its requests use the active Codex account's data and billing settings. Do not expose an API configured for Codex to untrusted users, and do not point a provider at an endpoint you do not trust.

## Local development

Manim runs in a separate process with a per-job working directory, a 240-second timeout, cancellation support, process-group cleanup, logs, and MP4 signature verification. Its environment is allowlisted so API, database, broker, and provider credentials are not inherited. Local mode is process separation, not a complete OS sandbox: the process shares the host account's filesystem and network permissions. Keep local API access on a trusted machine.

## Compose deployment

The supplied Compose file separates the API from the Celery Manim worker. The API can reach PostgreSQL, Redis, Qdrant, and an egress network for configured OpenAI calls. The worker only joins the internal service network, has no external route, and runs as non-root with dropped Linux capabilities, `no-new-privileges`, a read-only root filesystem, bounded writable locations, and process/memory limits. Render input remains generated Manim source from registered graph operations. This is container-level isolation; stronger per-job isolation and production hardening remain necessary before accepting arbitrary public workloads.

## Artifact handling

Each job uses a UUID directory under the configured data root. The API returns video only after Manim exits successfully and a non-empty MP4 is found, signature-checked, and persisted through the configured artifact store. Local storage is the default; S3-compatible storage keeps bucket credentials in the API/worker environment, outside the renderer subprocess allowlist. Logs are retained with the job. Users control access to local project and render files through filesystem permissions. In Compose, the worker's default internal-only network must be extended to reach an external object-storage endpoint; internal S3-compatible endpoints remain reachable on the internal network.
