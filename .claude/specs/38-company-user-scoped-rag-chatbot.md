Spec: Company- and User-Scoped RAG Chatbot

## Overview

Add an authenticated Retrieval Augmented Generation (RAG) chatbot. It answers questions only from documents the current user may directly view in their own company.

It adapts the supplied `langraph_rag_backend.py`: LangGraph message state, a tool node, recursive chunking, OpenAI chat/embeddings, and FAISS retrieval. It replaces that file's in-memory, per-thread PDF store and SQLite checkpointer with PostgreSQL metadata and locally persisted, company-scoped FAISS indexes.

The graph binds exactly one tool: `rag_tool`. Do not define, bind, import, or expose `get_stock_price`, `calculator`, web search, or any other tool. A vector index is a retrieval accelerator, never an authorization boundary.

## Depends on

- Step 28: Subdirectory-level direct access.
- Step 29: Navigation versus content-access semantics.
- Step 32: Antivirus scan state.
- Step 33: Document states and filtering.
- Step 34: Company-scoped document discovery.

## Routes

- `POST /api/v1/rag/query` - Submit `{ "question": "..." }`, requires `VIEW` and a logged-in user.
- `GET /api/v1/rag/history` - List the current user's history, newest first; requires `VIEW`.
- `DELETE /api/v1/rag/history/{query_id}` - Delete a history row owned by the current user; requires `DELETE`. A foreign-company or non-owner ID returns `404`.

Trim questions; reject empty input and input over 4,000 characters. Query responses contain `id`, `question`, `answer`, `created_at`, and de-duplicated `sources` (`document_id`, `document_title`, `file_name`, `chunk_index`, optional `source_page`). Never return a raw chunk, embedding, or `storage_path`.

When no eligible context exists, return a grounded no-answer message such as “I could not find an answer in the documents you can access” and do not call the LLM.

## Database changes

Create an Alembic revision in `backend/migrations/versions/`; production must use `alembic upgrade head`, not `create_db_and_tables()`.

### `rag_queries`

- `id` primary key; `company_id` FK to `companies.id`, indexed, non-null; `user_id` FK to `users.id`, indexed, non-null.
- `question` and `answer` text, non-null.
- `sources` JSON, non-null, default `[]`; store only source metadata.
- `created_at` UTC timestamp, indexed, non-null.
- Composite index `(user_id, company_id, created_at)`.

### `document_chunks`

- `id` primary key; `document_id` FK to `documents.id`, indexed, non-null; `company_id` FK to `companies.id`, indexed, non-null.
- `chunk_index` integer, `content` text, `content_hash` fixed-length hash, `indexed_at` UTC timestamp, all non-null.
- `source_page` nullable integer.
- Unique `(document_id, chunk_index)` and index `(company_id, document_id)`.

PostgreSQL holds chunks and synchronization metadata. FAISS holds vectors locally: do not add pgvector or serialize vectors into PostgreSQL. History may be deleted; the audit event is immutable.

## FAISS storage and lifecycle

- Add `RAG_INDEX_ROOT` to `core/config.py`. Resolve relative values from `APP_ROOT`; configure it outside `STORAGE_ROOT`, backup roots, and application source. Use an `.env`/deployment path in production.
- Store one persistent FAISS index per company at `RAG_INDEX_ROOT/<company.short_name>/`. Use the existing short-name validation, resolve the path, and prove it remains under `RAG_INDEX_ROOT`.
- Persist index metadata for `company_id`, `document_id`, `chunk_id`, `chunk_index`, and `source_page`, never `storage_path`.
- Serialize loads/updates/saves with a per-company in-process lock. Save through a temporary sibling and atomic replacement so queries do not load partial data.
- Before adding a document, remove its old vectors. A missing, corrupt, or stale index fails closed and is rebuilt from that company's `document_chunks`; it must never fall back to another company or an arbitrary global index.
- Provide a service-level/admin-maintenance rebuild entry point, not a public cross-company rebuild route. Update production backup/runbook documentation to include `RAG_INDEX_ROOT`; database backup alone does not preserve FAISS.

## Indexing

Create a dedicated RAG index service. `DocumentService` invokes it after committed uploads/replacements and removes vectors after archive, soft-delete, hard-delete, or ineligibility. An index failure must not roll back the completed document mutation; it must be safe to retry/rebuild.

- Index only `ACTIVE` documents with a clean antivirus scan.
- Initial extraction supports PDF only. Unsupported active documents are skipped, not rejected.
- Resolve files only with `documents.utils.resolve_storage_path(document.storage_path, company)`.
- Extract text with existing `pypdf`; preserve 1-based page numbers. Split using `RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)` and skip blanks.
- Set configurable maximum extraction characters/chunks per document to avoid hostile PDF memory use.
- Moving a document does not require re-embedding, but every query re-checks its current authorization.
- Private variants, annotations, memos/correspondence attachments, and non-PDF files are out of scope unless represented as eligible `Document` PDFs.

## Authorization and graph

The graph's user/company context comes only from server-owned `configurable` data. Clients provide only the question. `rag_tool` must:

1. Search only the current company index.
2. Over-fetch a bounded candidate set (for example, 20 candidates for 4 final chunks).
3. Load matching document/directory/category rows with SQLModel parameterized queries.
4. Keep a chunk only when its document is active, still belongs to the current company, passes `ensure_document_access()`, and passes `ensure_document_user_level_access()`.

Direct document access is mandatory; navigation-only parent access never exposes text. Preserve 404 behavior for non-admin denials. SUPERADMIN has no company document scope and receives service-layer `403`.

`backend/rag/graph.py` uses LangGraph message aggregation, a chat node, `ToolNode([rag_tool])`, and `tools_condition`. The system prompt requires `rag_tool` for document facts, limits answers to returned context, demands source citation, and says when evidence is insufficient. The graph binds exactly `[rag_tool]`.

Create graph/provider clients lazily so migrations/tests do not require credentials. Do not use `SqliteSaver`; `rag_queries` is the query history. Provider failure returns a generic `503`, persists no fabricated result, and logs no question, chunk text, API key, or full provider response.

## Files to create

- `backend/rag/__init__.py`, `models.py`, `schemas.py`, `service.py`, `router.py`, `graph.py`, and `index_service.py`.
- `backend/tests/test_rag.py`.
- `backend/migrations/versions/<revision>_add_rag_tables.py`.
- `dms-app/src/api/rag.api.ts` and `dms-app/src/pages/RagChatPage.tsx`.

## Files to change

- `backend/main.py` - import RAG models as required and register `/api/v1/rag`.
- `backend/middleware/rbac.py` - POST/GET -> `VIEW`; DELETE -> `DELETE`, with matching endpoint dependencies.
- `backend/core/config.py` - provider/model, `RAG_INDEX_ROOT`, retrieval/chunk/extraction limits.
- `backend/requirements.txt` - dependencies below.
- `backend/documents/service.py` - lifecycle synchronization only after successful mutations.
- `backend/audit/models.py` and `backend/migrations/env.py` as required.
- `dms-app/src/App.tsx` and application navigation - protected `/rag` page.

## Dependencies

Add versions compatible with the selected LangChain release:

- `langgraph`
- `langchain-core`
- `langchain-community` (FAISS/text splitting)
- `langchain-openai` (the supplied backend's provider)
- `faiss-cpu`

`pypdf` already exists. Do not add DuckDuckGo, Alpha Vantage, `requests` for tools, a SQLite checkpointer, pgvector, or alternate provider packages.

## Frontend and audit

The protected `/rag` page offers a question input, loading/error states, answer and clickable source references through existing authorized document-view routes, plus history deletion when DELETE is held. Its API module imports `apiClient` from `./client`, never `apiRoot` from `./base`. Never render provider errors, paths, raw chunks, or embeddings.

After a successful persisted query and history deletion, call `AuditService.log_event()` with actor/company, safe query metadata, cited-source count, and an RAG-specific action. Do not put retrieved text into audit metadata.

## Test plan

Tests use SQLite in-memory and mock the extractor, embeddings, FAISS persistence, and graph/LLM; they make no network request and require no key. Patch normal engine locations plus introduced RAG module state.

- Success persists scoped history and returns sources.
- History/deletion enforce user and company ownership.
- Second-company vectors/chunks never reach the tool, graph, response, or history.
- Category/directory direct grants work; navigation-only access fails; user-level restrictions are rechecked after retrieval.
- Inactive, deleted, unclean, missing, unsupported, and stale-index documents are excluded.
- Only `rag_tool` is bound; calculator/stock/web tools are absent.
- Empty retrieval avoids LLM invocation; provider errors are safe 503s.
- Verify 401, 403, and 404 behavior, including SuperAdmin denial.
- Verify upload/re-index, removal, rebuild, tenant-safe paths, and local persistence.
- `pytest -q` passes apart from the two documented baseline failures; `ruff check .`, `black .`, `mypy backend/`, `npm run lint`, and `npm run build` pass.

## Definition of done

- [ ] Answers are grounded solely in directly accessible company documents.
- [ ] LangGraph uses only `rag_tool`.
- [ ] PostgreSQL metadata/history and local, durable, isolated FAISS indexes work and can rebuild.
- [ ] Document lifecycle keeps eligible PDFs current.
- [ ] Authorization is rechecked after vector retrieval and before LLM context.
- [ ] Frontend, audit, migration, backend tests, and frontend checks meet this spec.
