# Security and execution model

The renderer boundary, deployment tradeoffs, and verification requirements are recorded in [ADR-012](adr/012-rendering-security.md).

## Source trust

The API accepts normalized graph data. It rejects unknown component IDs, unknown parameters, incompatible handles, missing required inputs, dependency cycles, out-of-range values, unsafe function-expression syntax, and unsupported formula commands before compilation. The compiler emits source from fixed templates. The API does not accept custom Python source for execution.

Function plots allow arithmetic and calls to `sin`, `cos`, `tan`, `exp`, `log`, `sqrt`, and `abs`, parsed through a small AST allowlist. Formula text uses a restricted set of characters and LaTeX commands. Plain text is passed to Manim `Text`, not evaluated as Python.

AI requests go only to the configured provider. The OpenAI adapter sends stateless Responses requests with `store: false`; the Ollama adapter targets the configured Ollama server and does not send an API key. The optional Codex adapter invokes the local CLI in an empty temporary directory with a read-only sandbox and ephemeral session files; it leaves the Codex auth cache under CLI control. Its requests use the active Codex account's data and billing settings. Do not expose an API configured for Codex to untrusted users, and do not point a provider at an endpoint you do not trust.

## API admission controls

The API rejects request bodies above 8 MiB by default (`MANIM_STUDIO_MAX_REQUEST_BYTES`). Asset uploads keep their own streaming limit. Local mode supports the optional shared `MANIM_STUDIO_API_TOKEN`. The hosted beta uses administrator-provisioned accounts, revocable `Secure` and `HttpOnly` session cookies, origin and CSRF validation on writes, and account-scoped queries. Shared API tokens do not authenticate hosted sessions. Requests to another account’s resource return 404. [Hosted beta setup](HOSTED_BETA.md)

## Local development

Manim runs in a separate process with a per-job working directory, a 240-second timeout, cancellation support, process-group cleanup, logs, and MP4 verification. The environment allowlist excludes API, database, broker, and provider credentials. The local renderer shares the host account's filesystem and network permissions. Keep local API access on a trusted machine.

## Compose deployment

The base Compose file separates the API from the Celery Manim worker. The hosted overlay directs Manim preview and export jobs to a Linux host broker through a private Unix socket. The broker launches one container per job with no network, a read-only image, capped scratch mounts, CPU, memory and process limits, and a wall-clock deadline. It accepts scene text and an optional label plan and keeps the Docker socket outside both application containers. Render input remains generated Manim source from registered graph operations. Keep signup closed while running the hosted release gates. [Deployment and verification](HOSTED_BETA.md)

## Artifact handling

Each job uses a UUID directory under the configured data root. After Manim exits successfully, the worker checks the MP4 signature, decodes the video, verifies the render profile, and records its hash in the artifact manifest. The API returns the video after publication through the configured artifact store. Local storage is the default. S3-compatible storage keeps bucket credentials in the API and worker environment, outside the renderer subprocess allowlist. Logs are retained with the job. Users control access to local project and render files through filesystem permissions. In Compose, the worker's default internal-only network can reach internal S3-compatible endpoints. An external object-storage endpoint requires a route from the worker.
