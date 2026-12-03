# Plan: Diagnose and fix RAG accuracy + latency (Gemini)

**Repo:** `E:\xfl-projects\dms`
**Plan file:** `.kilo\plans\1796140683000-rag-accuracy-latency.md`
**Related spec:** `specs/38-company-user-scoped-rag-chatbot.md`
**Prior migration:** `.kilo\plans\1796140680000-rag-google-genai-migration.md` (OpenAI→Gemini, complete)

---

## Goal

Fix two RAG issues end-to-end without frontend changes:

1. **Accuracy:** chatbot repeatedly returns the fallback answer `"I could not find an answer in the documents you can access"` even when an authorized, indexed document contains the answer.
2. **Latency:** query responses are slow.

---

## Root causes (from direct code reading)

### Accuracy

- **RC-A1 — Bogus/truthy API key silently kills generation.** `GOOGLE_API_KEY` resolves to `AQ.Ab8RN6J...` (Azure-style; Google keys start with `AIza`). It is truthy, so `service.query()` constructs a real `ChatGoogleGenerativeAI` and calls `invoke()` (`rag/service.py:130-134`). The call fails (invalid key / no network); the `except` swallows it and `answer` remains the hardcoded default `"I could not find an answer..."` — so even when chunks are retrieved, the user always sees the fallback.
- **RC-A2 — No chunk content reaches the LLM.** Context is built as `"[{document_title}] {chunk_index}"` (`rag/service.py:132`) — title + chunk index only, **never the actual chunk text**. Even with a valid key Gemini cannot ground an answer and emits a "no information" response.
- **RC-A3 — Graph/`rag_tool` unused.** `router.py` calls `RagService.query()` directly (`rag/router.py:15-17`); `graph.py`/`rag_tool` is never wired in, so `rag_tool` output never reaches Gemini, violating spec 38 ("`rag_tool` output supplied to Gemini in the final generation turn"; "graph binds exactly `[rag_tool]`").
- **RC-A4 — Hardcoded default answer.** `answer` is initialized to the fallback string and overwritten only on LLM success (`rag/service.py:86,134`); there is no verified "empty authorized retrieval → no-answer" path distinct from provider failure.

### Latency

- **RC-L1 — FAISS reloaded from disk every query.** `load_index()` calls `FAISS.load_local()` per request with no in-memory cache (`rag/index_service.py:114-136`).
- **RC-L2 — N+1 DB queries per candidate.** For each of up to `FETCH_K=20` candidates, `ensure_document_access` + `ensure_document_user_level_access` each issue separate DB queries (`rag/service.py:100-107`).
- **RC-L3 — No bounded context length.** Full candidate context is passed to the LLM.
- **RC-L4 — Full index rebuild on every upload.** `index_document` rebuilds the whole company FAISS index (`rag/service.py:249`); out of scope for this fix but noted.

---

## Design decisions (resolved)

| Decision | Rationale |
|---|---|
| Route `POST /api/v1/rag/query` through the compiled LangGraph | Spec 38 requires `rag_tool` to be the only tool and its output to reach Gemini in the final turn. `rag_tool` performs retrieval; the LLM generates from tool results. |
| `rag_tool` does real retrieval: bounded over-fetch (`FETCH_K`) → auth filter → company scope → return source-labelled context (doc title + chunk text + page) | Fixes RC-A2 (real content) and RC-A3 (tool output → LLM). Keeps only `rag_tool`. |
| Treat missing / non-`AIza`-prefixed `GOOGLE_API_KEY` as "no provider": skip LLM, return no-answer answer + retrieved sources (200). Call LLM only when key is valid-format; if invoke raises → generic 503 (no question/chunk/key/provider-response logging) | Fixes RC-A1 gracefully in dev without a valid key; matches spec "provider failure → 503" only for genuine provider errors. |
| In-memory FAISS cache keyed by `(company_id, embedding_fingerprint)`; invalidate on reindex/rebuild | Fixes RC-L1; never reload/re-deserialize from disk per query. |
| Batch candidate lookups: one parameterized `IN (...)` query each for Documents, Directories, Categories, DocumentUserLevelLink; reuse `get_effective_directory_ids` for grant coverage | Fixes RC-L2 (~5 queries/request instead of N+1). Preserves 404-for-non-admin and SUPERADMIN-403 semantics. |
| Cap final chunks (`RAG_RETRIEVAL_FINAL_K`) and context length (`RAG_CONTEXT_MAX_CHARS`); keep deterministic `temperature=0` | Fixes RC-L3; concise factual answers. |
| Keep sync FastAPI endpoint + `graph.invoke()` in FastAPI threadpool; each request uses its own SQLModel session | Session-safe; async not required since the sync endpoint already runs off the event loop. |
| Keep fingerprint validation + invalidate/rebuild on mismatch (already in `index_service.py`); never mix OpenAI/Gemini vectors | Already implemented; retained. |
| Keep lazy Gemini client construction | No key required for imports/migrations/tests. |

---

## Files to change

1. `backend/rag/graph.py` — `build_rag_tool()` performs real retrieval (bounded over-fetch + auth filter + company scope) and returns source-labelled context; graph wires tool result into LLM generation; lazy LLM client; only `rag_tool` bound.
2. `backend/rag/service.py` — `query()` delegates retrieval+generation to the graph; key-format guard (`AIza` prefix); no-answer only on verified empty retrieval; provider failure → 503; phase timing instrumentation (no sensitive data logged); remove direct retrieval/LLM from `query()`.
3. `backend/rag/router.py` — invoke the compiled graph for `/query`.
4. `backend/rag/index_service.py` — add in-memory FAISS cache keyed by `(company_id, fingerprint)` with invalidation on `rebuild_company_index`/`add_document_chunks`/`remove_document`.
5. `backend/core/config.py` — add `RAG_RETRIEVAL_FINAL_K` (default 4) and `RAG_CONTEXT_MAX_CHARS` (default 2000); keep model names provider/settings-based; `GOOGLE_API_KEY` already present.
6. `backend/tests/test_rag.py` — add the required tests (see below).

No frontend changes.

---

## Ordered task list

1. Add `RAG_RETRIEVAL_FINAL_K` and `RAG_CONTEXT_MAX_CHARS` to `core/config.py`.
2. Add in-memory FAISS index cache + invalidation to `index_service.py` (keep fingerprint validation/rebuild).
3. Rewrite `build_rag_tool()` in `graph.py` to do real batch retrieval returning source-labelled context; compile graph so tool result → LLM.
4. Update `router.py` `/query` to invoke the compiled graph.
5. Update `service.py query()`: delegate to graph, key-format guard, no-answer on empty retrieval, 503 on provider failure, aggregate phase timings, no sensitive logging.
6. Add tests to `tests/test_rag.py`.
7. Run `pytest -q`, `ruff check .`, `black .`, `mypy backend/`; verify zero OpenAI references in backend.
8. Capture before/after timing for a representative query.

---

## Tests to add (`backend/tests/test_rag.py`)

- Known OMS/cost-reduction question retrieves the expected authorized chunk and produces a grounded answer (mocked LLM derives answer from context).
- A document from another company never contributes to retrieval or response.
- A user without direct document access cannot retrieve the document, even if a vector exists.
- Old OpenAI / stale index fingerprint forces a Gemini reindex before retrieval.
- `rag_tool` is called exactly once per question and its output reaches the model.
- Empty authorized retrieval returns the defined no-answer answer with no LLM invocation.
- Cached index reuse avoids repeated disk loads (`load_index` hits cache on repeat).
- One query does not invoke redundant embedding/search/tool operations.

Mocks: Google Gemini LangChain classes (`ChatGoogleGenerativeAI`, `GoogleGenerativeAIEmbeddings`); no network; no live key required (lazy init).

---

## Validation

- `pytest -q` from `backend/` → only the 2 documented baseline failures unrelated to RAG.
- `ruff check .`, `black .`, `mypy backend/` → no new errors introduced by changed files.
- Zero `langchain_openai` / `ChatOpenAI` / `OpenAIEmbeddings` / `RAG_OPENAI_API_KEY` references in `backend/`.
- Before/after timing measurements for a representative query (disk reload eliminated; DB queries reduced).

---

## Risks / open items

- End-to-end LLM answer correctness requires a **valid Google API key** (`AIza...`). Without one, CI tests use a mocked LLM to verify grounding logic and no-answer behavior. Flag as a dependency for live accuracy verification.
- Batching directory-grant access must preserve 404-for-non-admin denials and SUPERADMIN `403`.
- Cache invalidation must cover all rebuild paths (upload, remove-document, fingerprint mismatch).
- `index_document` full-rebuild-on-upload (RC-L4) is noted but out of scope for this fix.
