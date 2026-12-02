# Implementation Plan: Company- and User-Scoped RAG Chatbot

## Goal

Add an authenticated RAG chatbot under `/api/v1/rag` using LangGraph with exactly one tool, `rag_tool`, company-scoped persistent FAISS indexes, PostgreSQL metadata/history, and strict post-retrieval authorization.

## Ordered implementation

1. Config and dependencies
   - Add `RAG_INDEX_ROOT` to `core/config.py`, resolve relative paths from `APP_ROOT`, outside storage/backup roots.
   - Add OpenAI provider/model settings and retrieval/chunk/extraction limits.
   - Add required packages to `backend/requirements.txt`: `langgraph`, `langchain-core`, `langchain-community`, `langchain-openai`, `faiss-cpu`.
   - Add per-company lock utility for index serialization.

2. Database migration
   - Create Alembic revision in `backend/migrations/versions/` for `rag_queries` and `document_chunks`.
   - Add SQLModel models in `backend/rag/models.py`.
   - Register models in `backend/main.py` imports if needed.

3. Index service
   - Implement `backend/rag/index_service.py`.
   - Persistent FAISS index per company at `RAG_INDEX_ROOT/<validated short_name>/`.
   - Atomic save via temp sibling and replacement; per-company in-process lock.
   - Metadata stores document/chunk/chunk_index/source_page, never storage path.
   - Remove old vectors before re-indexing a document.
   - Rebuild from `document_chunks` if index missing/corrupt/stale.
   - Fail closed on cross-company or invalid paths.

4. Indexing integration
   - Add `backend/rag/service.py` indexing orchestration.
   - Index only ACTIVE documents with clean AV scan; PDF only; skip unsupported.
   - Resolve files via `documents.utils.resolve_storage_path`.
   - Extract with `pypdf`, preserve 1-based pages, split with `RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)`, skip blanks.
   - Enforce max extraction chars/chunks.
   - Hook `DocumentService` mutations: after committed upload/replacement index; after archive/soft-delete/hard-delete/ineligibility remove vectors. Index failure must not roll back document mutation.

5. RAG tool and graph
   - Implement `rag_tool` with server-owned company/user context from configurable data.
   - Search current company index only, over-fetch bounded candidates, load rows with parameterized SQLModel queries.
   - Keep chunks only when document active, same company, `ensure_document_access()`, and `ensure_document_user_level_access()`.
   - Preserve 404 for non-admin denials; SUPERADMIN gets service-layer 403.
   - Implement `backend/rag/graph.py` with LangGraph message aggregation, chat node, `ToolNode([rag_tool])`, `tools_condition`.
   - System prompt requires `rag_tool` for document facts, limits answers to context, demands citations, says insufficient evidence.
   - Bind only `[rag_tool]`.
   - Lazy client creation; no `SqliteSaver`; no network in tests.
   - Provider failure returns generic 503, persists no result, logs no sensitive data.

6. API router
   - `POST /api/v1/rag/query`: validate/trim question, reject empty and >4000 chars, run graph, persist `rag_queries`, return id/question/answer/created_at/de-duplicated sources.
   - Empty retrieval returns grounded no-answer without LLM call.
   - `GET /api/v1/rag/history`: current user, newest first.
   - `DELETE /api/v1/rag/history/{query_id}`: owner only; foreign/non-owner returns 404.
   - RBAC: POST/GET -> VIEW, DELETE -> DELETE with endpoint dependencies.
   - Audit after successful persisted query and history deletion with safe metadata only.

7. Frontend
   - Add `dms-app/src/api/rag.api.ts` importing `apiClient` from `./client`.
   - Add protected `/rag` page with question input, loading/error states, answer, clickable source references, history deletion when DELETE held.
   - Register route in `dms-app/src/App.tsx` and navigation.
   - Never render provider errors, paths, raw chunks, or embeddings.

8. Tests
   - Add `backend/tests/test_rag.py`.
   - Mock extractor, embeddings, FAISS persistence, graph/LLM; no network or keys.
   - Patch engine locations and RAG module state.
   - Cover success/history/deletion scoping, second-company isolation, direct grants, navigation-only failure, user-level recheck, inactive/deleted/unclean/missing/unsupported/stale exclusion, only `rag_tool` bound, empty retrieval no LLM, safe 503, 401/403/404/SuperAdmin, upload/re-index/removal/rebuild/tenant-safe paths/persistence.
   - Run `pytest -q`, `ruff check .`, `black .`, `mypy backend/`, `npm run lint`, `npm run build`.

## Key risks and controls

- Authorization is rechecked after vector retrieval; vector index is never the authorization boundary.
- Company index path validation prevents cross-tenant access.
- Atomic index writes prevent partial reads.
- Provider failures are converted to generic 503 with no persisted fabricated result.
- Document lifecycle hooks keep indexes current without rolling back document mutations.

## Immediate fix: missing hashlib import

Root cause from backend log: `rag/service.py::_content_hash` calls `hashlib.sha256`, but `hashlib` was removed during the splitter import edit. This aborts indexing, so `document_chunks` stays empty and retrieval returns no answer.

Implementation tasks:
1. Re-add `import hashlib` to `backend/rag/service.py`.
2. Re-upload the PDF.
3. Verify indexing succeeds and chunks are persisted.
4. Retry the RAG query.

## Why no answer after upload

Likely root causes:
1. Upload indexing is wrapped in `try/except: pass`, so a silent exception leaves `document_chunks` empty.
2. `resolve_storage_path(document.storage_path, company)` may fail or return a non-existent path.
3. The FAISS rebuild may fail due to missing OpenAI key or LangChain import.
4. The query may use a different company/user scope than the uploaded document.
5. Existing documents uploaded before indexing was added are not indexed.

Implementation tasks:
1. Replace silent exception handling with structured logging in `DocumentService.upload_document`.
2. Add a retryable `RagService.index_document` call and log failures.
3. Add an admin/maintenance rebuild endpoint or script for existing documents.
4. Verify `document_chunks` count and FAISS index files after upload.
5. Add tests for indexing success and query retrieval with a mocked PDF.

## Why no answer and indexing implementation

The current service returns the no-answer message when retrieval yields no authorized chunks. `RagService.index_document` is a no-op, and `DocumentService` never populates `document_chunks` or FAISS, so eligible PDFs are not indexed.

Implementation tasks:
1. Implement PDF extraction and chunk persistence in `rag/service.py` or `rag/index_service.py`.
2. Add `RagService.index_document(document, company)` to extract, chunk, hash, store `DocumentChunk`, and rebuild the company FAISS index.
3. Add `remove_document` support for archive, soft-delete, hard-delete, and ineligibility.
4. Hook `DocumentService` upload/replacement to index after commit; removals to remove vectors.
5. Index only ACTIVE documents with clean AV scan; PDF only; skip unsupported.
6. Use `documents.utils.resolve_storage_path`.
7. Add rebuild entry point for corrupt/stale indexes.
8. Verify with an indexed PDF and a query that returns sources.

## 422 diagnosis and fix plan

1. Capture the exact failure:
   - Log in as an existing non-SuperAdmin user.
   - POST `/api/v1/rag/query` with `Content-Type: application/json` and body `{"question":"What documents mention retention requirements?"}`.
   - Record the full 422 JSON, especially `detail`.

2. Most likely causes to verify in order:
   - Request body is not JSON or uses the wrong field name.
   - Frontend sends an empty/whitespace question despite UI guards.
   - Backend route expects a different body shape.
   - RBAC/dependency returns a validation-style 422 before reaching the handler.

3. Fix only after confirming `detail`:
   - If `body.question` is missing, align frontend payload and backend schema.
   - If empty string fails Pydantic, add a clear validator or keep service-level 422.
   - If content type is wrong, fix the frontend `apiClient` call.
   - If the failure is dependency-related, correct the dependency without weakening auth.

4. Keep validation meaningful:
   - Empty/whitespace question -> 422 with `detail`.
   - Question > 4000 chars -> 422 with `detail`.
   - Missing question -> FastAPI 422 with field error.

5. Tests:
   - Valid authenticated query returns 200 and persisted history.
   - Missing `question` returns 422.
   - Empty/whitespace question returns the intended 422.
   - Frontend `queryRag` posts `{ question }`.

6. Verify:
   - Authenticated POST succeeds.
   - Run backend tests and frontend lint/build.

## Frontend completion

1. Register `RagChatPage` lazy import in `dms-app/src/App.tsx`.
2. Add protected route `/rag` inside authenticated `AppLayout` routes.
3. Add navigation link to `/rag`.
4. Enhance page with history loading/deletion and clickable source references.
5. Run `npm run lint` and `npm run build`.
- FAISS root must be included in production backup/runbook documentation.
