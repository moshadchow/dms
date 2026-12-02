# Plan: Replace RAG OpenAI integration with Google Generative AI (Gemini)

**Repo:** `E:\xfl-projects\dms`
**Plan file:** `.kilo\plans\1796140680000-rag-google-genai-migration.md`

## Goal

Replace the RAG backend's OpenAI/LangChain integration with Google Generative AI:
- Chat/generation: `gemini-3.8-flash` via `ChatGoogleGenerativeAI`
- Embeddings: `gemini-embedding-2` via `GoogleGenerativeAIEmbeddings` (runtime model name `models/gemini-embedding-2`)

No source-code edits are made by this plan; it is for an implementation-capable agent to execute. Frontend is out of scope.

## Context / current state (verified by reading files)

- RAG module lives in `backend/rag/` (`__init__.py`, `models.py`, `schemas.py`, `service.py`, `router.py`, `graph.py`, `index_service.py`). `__init__.py` is empty.
- OpenAI usage is confined to 4 files (confirmed via repo-wide grep; no other backend file references OpenAI):
  - `backend/core/config.py:147-149` — `RAG_OPENAI_API_KEY` (a hardcoded real key — security issue), `RAG_CHAT_MODEL="gpt-4o-mini"`, `RAG_EMBEDDING_MODEL="text-embedding-3-small"`.
  - `backend/rag/graph.py:4,17` — `from langchain_openai import ChatOpenAI`; `ChatOpenAI(model=settings.RAG_CHAT_MODEL, api_key=settings.RAG_OPENAI_API_KEY or None)`.
  - `backend/rag/index_service.py:8,48` — `from langchain_openai import OpenAIEmbeddings`; `OpenAIEmbeddings(model=settings.RAG_EMBEDDING_MODEL, api_key=...)`.
  - `backend/rag/service.py:91-94` — lazy `from langchain_openai import ChatOpenAI` inside `query()`.
- `backend/requirements.txt` does **not** list `langchain-openai` (nothing to remove there). It also does not list any langchain/google packages.
- `backend/main.py:154` registers `rag_router` at `/api/v1/rag`. No OpenAI reference.
- `.env` (root) contains `RAG_OPENAI_API_KEY`, `RAG_CHAT_MODEL`, `RAG_EMBEDDING_MODEL` (lines 84-86). No `.env.example` exists (glob found none).
- No existing RAG tests; `tests/` has no `langchain_openai`/`ChatOpenAI`/`OpenAIEmbeddings` mocks (grep clean).
- Spec 38 (`specs/38-company-user-scoped-rag-chatbot.md`) defines the RAG architecture: one `rag_tool` only, company-scoped FAISS, PostgreSQL chunk metadata, post-retrieval authorization checks, lazy clients, 503 on provider failure, no keys/questions/logged.
- Baseline: `pytest -q` healthy = 2 failed, 686 passed (the 2 are pre-existing, unrelated to RAG).

## Decisions

1. **Config (`backend/core/config.py`)**
   - Remove `RAG_OPENAI_API_KEY` entirely (and its committed hardcoded value).
   - Add `GOOGLE_API_KEY: str = ""` (empty default so import/migrations/tests never need a key).
   - Change `RAG_CHAT_MODEL: str = "gemini-3.8-flash"`.
   - Change `RAG_EMBEDDING_MODEL: str = "gemini-embedding-2"`.
   - Add `RAG_EMBEDDING_PROVIDER: str = "google"` for the fingerprint.
   - Model names come from settings; nothing hard-codes `gemini-3.8-flash`/`gemini-embedding-2` in multiple files.

2. **Embedding model name formatting**
   - Keep `settings.RAG_EMBEDDING_MODEL = "gemini-embedding-2"` (matches required `.env.example` line).
   - In `index_service`, build the Google model name as `settings.RAG_EMBEDDING_MODEL` if it already starts with `models/`, else `f"models/{settings.RAG_EMBEDDING_MODEL}"` → runtime `models/gemini-embedding-2`.
   - Chat model used directly: `settings.RAG_CHAT_MODEL` = `gemini-3.8-flash`.

3. **Clients (`graph.py`, `index_service.py`, `service.py`)**
   - Imports: `from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings`. Remove all `langchain_openai` imports.
   - Lazy initialization: module-level cached factories (`_llm`/`_embeddings`) constructed on first call, never at import time. `ChatGoogleGenerativeAI(model=settings.RAG_CHAT_MODEL, google_api_key=settings.GOOGLE_API_KEY, temperature=0)`; `GoogleGenerativeAIEmbeddings(model=<models/...>, google_api_key=settings.GOOGLE_API_KEY)`.
   - If `settings.GOOGLE_API_KEY` is empty, the LLM path is skipped (grounded no-answer) — no hard failure at import.

4. **requirements.txt**
   - `langchain-openai` is not present → nothing to remove. Confirm no other backend usage before/after (grep confirmed none).
   - Add `langchain-google-genai==<pin>`. Pin TBD at implement time: run `pip show langchain-core langgraph` in the backend env and choose a `langchain-google-genai` version compatible with them. Do not guess the pin.

5. **Embedding fingerprint + index invalidation (index_service.py)**
   - Fingerprint = `f"{settings.RAG_EMBEDDING_PROVIDER}:{<models/embedding model name>}"` (e.g. `google:models/gemini-embedding-2`).
   - Persist fingerprint in a sidecar file `embedding_meta.json` inside each company index dir (`RAG_INDEX_ROOT/<company.short_name>/`), written by `rebuild_company_index` alongside `FAISS.save_local`.
   - `load_index`: read sidecar fingerprint; if missing, corrupt, or different from the configured fingerprint → invalidate (delete the company's index files) and rebuild from `document_chunks`; never mix OpenAI and Gemini vectors; never fall back to another company/global index.
   - Keep per-company threading lock and FAISS local/company-scoped behavior.

6. **Security / authorization (preserve, do not weaken)**
   - FAISS remains local and company-scoped; PostgreSQL holds chunk/query metadata only (no vectors).
   - `rag_tool` remains the only LangGraph tool; no Google Search/grounding/web/calculator/stock tool.
   - Post-retrieval company, directory, document, user-level authorization checks (`ensure_document_access`, `ensure_document_user_level_access`, active status, company match) run before context reaches Gemini; non-admin denials stay 404; SUPERADMIN gets 403.
   - `GOOGLE_API_KEY` never returned in API responses or logs; never committed (`.env`/deployment only).
   - Provider failure → generic 503, no fabricated result, no question/chunk/key/full provider response logged.

7. **`.env` and `.env.example`**
   - `.env`: replace the `RAG_OPENAI_API_KEY` line with `GOOGLE_API_KEY=` (empty); set `RAG_CHAT_MODEL=gemini-3.8-flash`; set `RAG_EMBEDDING_MODEL=gemini-embedding-2`.
   - `.env.example`: does not exist → create it with exactly:
     ```
     GOOGLE_API_KEY=
     RAG_CHAT_MODEL=gemini-3.8-flash
     RAG_EMBEDDING_MODEL=gemini-embedding-2
     ```

8. **Tests (`backend/tests/test_rag.py`)**
   - Mocks use Google Gemini LangChain classes (`ChatGoogleGenerativeAI`, `GoogleGenerativeAIEmbeddings`), not OpenAI classes.
   - Test: configured Gemini model names are used (chat = `gemini-3.8-flash`, embedding = `models/gemini-embedding-2`).
   - Test: an old/different embedding fingerprint triggers index invalidation + rebuild from `document_chunks` rather than mixed-vector retrieval.
   - Keep using SQLite in-memory; no network; no live key required (lazy init + mocked clients).

## Files to change

1. `backend/core/config.py` — swap OpenAI key/settings for `GOOGLE_API_KEY` + Gemini model defaults + provider.
2. `backend/rag/graph.py` — Gemini chat client, lazy, one tool only.
3. `backend/rag/index_service.py` — Gemini embeddings client, lazy, fingerprint sidecar, invalidation/rebuild.
4. `backend/rag/service.py` — Gemini LLM call, key-gated, authorization preserved.
5. `backend/requirements.txt` — add `langchain-google-genai` pin (TBD verify).
6. `backend/.env` — replace OpenAI key line; update model lines.
7. `backend/.env.example` — create (3 lines).
8. `backend/tests/test_rag.py` — create (model-name test + fingerprint-rebuild test + Google mocks).

## Validation

- `pytest -q` from `backend/` → expect only the 2 documented baseline failures (unrelated to RAG).
- `ruff check .`, `black .`, `mypy backend/` → pass.
- Confirm no remaining `langchain_openai`/`ChatOpenAI`/`OpenAIEmbeddings`/`RAG_OPENAI_API_KEY` references in backend.

## Risks / open items

- Exact `langchain-google-genai` version pin depends on installed `langchain-core`/`langgraph`; implementer must run `pip show langchain-core langgraph` and pick a compatible pin before editing `requirements.txt`.
- Whether `GoogleGenerativeAIEmbeddings` requires the `models/` prefix is handled by prefix logic, so either settings value works.
- `.kilo\plans\` directory may need to exist before writing this plan (write tool should create parents).
