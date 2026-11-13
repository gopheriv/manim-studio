# Component retrieval and AI status

## Implemented corpus and retrieval

The seed corpus includes three `known_error_fix` records grounded in validator regression tests: unsafe function graph expressions, nonlinear easing on analytic physics paths, and partial timeline overlaps. Internal records cite the repository test file and Manim Studio version. Retrieval tests check that the relevant existing components carry this source evidence. Explicitly saved, validated graph templates are also loaded from SQL storage as `user_component` records and mapped to their existing registry component IDs. Save and delete refresh the live BM25 index. Embedding those records is part of the operator-triggered reindex, so saving a graph does not silently send it to an external provider.

The in-memory index loads versioned knowledge records from `services/api/app/retrieval/knowledge_seed.json`, extracts public class and method docstrings from the ManimCE package installed with the API, creates one searchable record per registry component, and parses the checked-in example projects as verified-example records. Curated ManimCE citations use version-pinned URLs and explicit supported-version metadata. An operator can also fetch the matching official ManimCE Sphinx API manual by inventory and HTML page. The loader keeps API class, module, function, method, and attribute records structurally distinct, chunks page text, maps documented symbols to stable registry IDs where possible, and preserves the official page URL, Manim version, retrieval date, and supported Manim version. Validated upstream records are cached under `MANIM_STUDIO_DATA_DIR/upstream_docs/`; API startup and ordinary reindexing use that cache without network access. Unmapped pages remain in the corpus with no component IDs and therefore cannot be returned as component candidates. The parser rejects cached records that refer to unknown component IDs.

`POST /api/ai/search-components` combines BM25 ranking with curated mathematical-animation synonyms, then boosts candidates whose component names, IDs, descriptions, or tags directly match the query. When an embedding provider and Qdrant are configured, it also retrieves dense nearest neighbors and fuses both ranked lists using weighted reciprocal-rank fusion. Each point records its embedding model, and queries filter to the configured model so changing models does not mix incompatible vector spaces. Category, tag, and ManimCE version filters are applied to final component candidates. Results include source evidence and excerpts, the matched terms, normalized ranking hints, and the active retrieval mode. Ranking does not prove port compatibility; the graph validator remains authoritative.

`POST /api/ai/reindex` rebuilds the in-memory index from checked-in sources, the installed Manim package, the component registry, examples, and any version-matched upstream-doc cache. To refresh upstream docs, send `{"includeUpstream": true, "maxPages": 800}`. The crawler reads the versioned `objects.inv` (up to 12 MiB), fetches Python API pages only from `docs.manim.community` (up to 2 MiB per page), caps indexed page text at 32 MiB, uses an 8-second request timeout and at most 16 fetch workers, and reports discovered, downloaded, failed-to-fetch-or-parse, and skipped counts. `maxPages` accepts 1–2,000. A failed inventory request returns HTTP 502; individual page failures are logged and returned as a partial crawl count. Some Sphinx builds leave the inventory version header blank; in that case the versioned URL and installed Manim version are authoritative. Successfully parsed pages replace their cached page records; failed and skipped pages retain the previous cached copy. Cached text is loaded on subsequent startup/reindex without contacting the docs host. If OpenAI embeddings and Qdrant are configured, reindex compares stable record IDs and content/model fingerprints and embeds only new or changed content. Corpus text is sent to an embedding provider only after the operator explicitly enables semantic indexing through reindex. The standard `text-embedding-3-small` model returns 1,536-dimensional vectors by default; this app configures the model and dimension explicitly. [OpenAI embedding guide](https://developers.openai.com/api/docs/guides/embeddings) describes the endpoint and dimension option. Qdrant uses a cosine collection and REST point retrieve, upsert, and query endpoints ([collections](https://qdrant.tech/documentation/manage-data/collections/), [retrieve points API](https://api.qdrant.tech/api-reference/points/get-points), [query points API](https://api.qdrant.tech/api-reference/search/query-points)).

If a semantic provider or Qdrant request fails, search logs the failure and falls back to BM25. This avoids turning an optional vector service outage into an unavailable local search endpoint. The API reports `semanticRetrievalConfigured` as configuration state; a successful search result's `retrievalMode` reports whether dense retrieval actually ran. Reindex returns the count of vectors indexed.

`POST /api/ai/search-components` ranks exact registry IDs and names first. With `includeDependencies: true`, it reserves slots for typed providers and includes the receiving port and compatible output handles. The editor uses this mode. Expansion and ranking both use the registry's declared Manim versions. [ADR-006](adr/006-typed-retrieval-dependencies.md)

`POST /api/ai/generate-graph` expands retrieved blocks with compatible providers and workflow companions. It sends up to 24 definitions and 16 source records to the generator. A diagnosable invalid draft can receive one local correction, with up to eight additional citations. The compiler validates the final graph. The editor requests a reviewable patch through `POST /api/ai/proposals`. The patch retains the source record IDs sent to both stages, and the user decides whether to apply it.

Explicit repair derives scope from the current compiler diagnostics and retrieves compatible replacements or input providers. Known fix records identify the relevant diagnostic codes, affected components, supported Manim versions, and regression sources. The provider receives a bounded scene excerpt and returns local edits. [ADR-007](adr/007-bounded-corrective-retrieval.md)

The OpenAI Responses adapter uses `text.format` with strict JSON Schema output, following the [Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses). The local Ollama adapter uses `/api/chat` with a JSON Schema in its `format` field. OpenAI requires `OPENAI_API_KEY` and `MANIM_STUDIO_LLM_MODEL`; Ollama requires `MANIM_STUDIO_LLM_PROVIDER=ollama` and an installed model named by `MANIM_STUDIO_LLM_MODEL`. The optional Codex CLI adapter requires the Codex CLI installed and authenticated under the same OS account as the API server; it uses the CLI's saved login and defaults to that CLI's selected model. Its subprocess runs in an empty temporary working directory with a read-only sandbox and ephemeral session files. The browser never sees provider credentials. When enabled, the prompt, existing graph parameter values, existing timeline, and retrieved registry metadata are sent to the configured provider; OpenAI Responses requests use `store: false`, while Codex requests follow the active Codex account's data-handling and billing settings. Configure remote providers only if their data handling is acceptable. If no provider is configured, generation returns HTTP 503; no canned graph response is returned.

`POST /api/ai/suggest-animation` is retrieval-only and filters results to the registered Animation category. `POST /api/ai/explain-node` validates the selected component's current parameters, retrieves supporting records, and asks the configured provider for a strict structured explanation, parameter notes, and caveats. The Inspector exposes the source links returned with that explanation. Node explanations return HTTP 503 if provider configuration is missing; invalid parameters return HTTP 422.

## Data sent to providers

When an operator runs reindex with semantic retrieval enabled, searchable text from documentation chunks, registry definitions, examples, and explicitly saved graph templates is sent to the configured embedding provider. Each semantic search sends the query text for embedding. Graph generation separately sends the user's prompt, existing graph parameter values, timeline, retrieved registry definitions, and retrieved evidence (which can include saved graph descriptions and block metadata) to the configured LLM. A repair sends the prompt, diagnostics, local graph and timeline context, compatible definitions, and repair evidence. Node explanation sends the selected component definition, validated parameter values, optional question, and retrieved evidence. Provider credentials remain on the API server. The Codex login file remains managed by the Codex CLI. The embedding adapter and OpenAI LLM adapter use the server-side `OPENAI_API_KEY`. The Ollama adapter sends no API key to its configured endpoint.

## Bilingual retrieval evaluation

Offline search normalizes Cyrillic words with Snowball and recognizes Russian aliases for 136 registered blocks. It prefers longer contiguous terms and can match reordered terms within an eight-token window. The notation matcher handles selected function equations, integrals, eigenvector equations, and the force equation. Results use the existing Manim version filters, dependency expansion, and source records. Unknown fully qualified registry IDs return an empty list and stop generation before a provider call. [Russian alias catalog](../services/api/app/knowledge_aliases_ru.json) and [Snowball](https://pypi.org/project/snowballstemmer/3.1.1/)

Run the same offline measurements from the repository root.

```text
python services/api/scripts/benchmark_retrieval.py
python services/api/scripts/benchmark_retrieval.py --dataset services/api/tests/fixtures/rag_russian_paraphrases.json
python services/api/scripts/benchmark_retrieval.py --dataset services/api/tests/fixtures/rag_eval.json
```

The benchmark loads the built-in seed, pinned installed Manim API docs, component registry, and bundled examples. It excludes local saved components, cached upstream pages, embeddings, and provider calls. The fixed bilingual fixture has 41 positive queries and five expected-empty queries. Recall averages the fraction of judged component IDs retrieved per positive query. MRR uses the first relevant result and nDCG uses the fixture's three relevance grades.

| Query group | Before Recall@5 | After Recall@1 | After Recall@5 | After Recall@10 | After MRR@10 | After nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| English | 93.75% | 58.33% | 100% | 100% | 1.000 | .980 |
| Mixed English and Russian | 52.38% | 54.76% | 100% | 100% | 1.000 | .953 |
| Russian | 0% | 58.33% | 100% | 100% | 1.000 | .978 |
| All positive queries | 27.24% | 57.72% | 100% | 100% | 1.000 | .974 |

All 79 judged component matches had compatible source evidence. Both expected known-fix citations were present. All five expected-empty queries passed, and the recorded ambiguity and version-compatibility violations were zero. On the separate 304-query English registry fixture, every top-ten ranking matched the baseline. In local runs, its median and p95 latency moved from 5.96 and 20.26 ms to 2.50 and 6.85 ms. The bilingual fixture measured 0.75 ms median and 7.79 ms p95 after the change.

The separate 12-query Russian paraphrase set reached 83.33% Recall@5, up from 41.67% with contiguous aliases alone. It still missed Riemann rectangles in a paraphrase with a different form of Riemann's name, projectile motion described as a thrown stone, and two verb-based requests for axis labels and camera rotation. These cases expose the limits of the curated vocabulary.

## Live generation evaluation

Install the API development dependencies, configure a provider, and run the benchmark from the repository root. The command below uses the signed-in Codex CLI. Set `MANIM_STUDIO_LLM_MODEL` to pin a model for comparison runs. The command also accepts `--provider openai` or `--provider ollama` with the corresponding configuration.

```text
python services/api/scripts/benchmark_generation.py --provider codex --output generation-report.json --fail-on-gate
```

The benchmark uses disposable SQLite state and offline retrieval. It submits five authored cases through `/api/ai/proposals`, reapplies each returned patch, and checks that the compiler produces source for the same IR. The fixture checks connected blocks, specified parameters and timings, preservation of the base scene, and symbolic equivalence or proof where applicable. The JSON report records the fixture hash, provider and configured model, per-case results, latencies, diagnostic codes, and observed draft and repair counts. [Benchmark fixture](../services/api/tests/fixtures/generation_eval.json)

The validity gates are 85% on the first pass and 95% after bounded repair. Each rate uses the entire fixture as its denominator. Task success also requires the fixture's scene checks. The unregistered block frequency uses the nodes in drafts that passed provider decoding. For a cost estimate, provide input and output USD rates per million tokens with `--usd-per-million INPUT OUTPUT`. The estimate requires complete token counts. User acceptance requires a human review.

The November 12 live run used the Codex CLI default model. All five patches passed on the first attempt and met the scene checks. The parabola expression and cubic derivative passed symbolic verification. The 17 draft nodes were registered and retrieved. Median proposal latency was 15.01 seconds and the slowest request took 23.75 seconds. The run recorded zero repair attempts, and the Codex adapter returned no token counts. [Verification baseline](INTELLIGENCE_ENGINE_BASELINE.md#live-generation-benchmark)

## Compiler repair benchmark

Run the benchmark in repair mode to evaluate the live provider on four scenes with known compiler diagnostics. Add `--render` to submit each candidate that passes the patch and scene checks to Manim for a 320×180 preview.

```text
python services/api/scripts/benchmark_generation.py --provider codex --mode repair --render --output repair-report.json --fail-on-gate
```

Each case first reproduces its declared diagnostic. The normal proposal endpoint then retrieves repair evidence and calls the provider. The grader requires exactly one repair call, the expected patch operations, the specified changes, and exact preservation of the remaining graph, timeline, and scene settings. When rendering is enabled, it checks the downloaded MP4 against its decoded manifest and records the visual assessment status. Proposal latency excludes rendering. The validity gate measures patch validity across the fixture, and task success includes the exact repair and requested render checks. [Repair fixture](../services/api/tests/fixtures/repair_eval.json)

The November 12 Codex CLI run repaired all four scenes in one call each. Median proposal latency was 8.35 seconds. All four 320×180 MP4s decoded and matched their manifest hashes. Visual assessment was complete for the projectile and partial for the three circle scenes because the approximate evaluator skips the native Create reveal. [Verification baseline](INTELLIGENCE_ENGINE_BASELINE.md#live-compiler-repair-benchmark)

## Remaining RAG work

Production evaluation still needs broader relevance judgments, additional ManimCE versions, cross-encoder comparisons, repeated live generation trials, and a live sample of automatic repair after generation. The API tests cover blocked unsupported IDs and schema-constrained fixture responses. Upstream change detection and the larger verified repair corpus remain open work.
