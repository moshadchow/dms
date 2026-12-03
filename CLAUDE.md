# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

---

## Commands

### Backend (run from repo root, `backend/` is the working directory)

```bash
# Install dependencies
pip install -r requirements.txt

# Apply database migrations (REQUIRED; run before first boot)
alembic upgrade head

# Seed initial data (roles, permissions, user levels, SuperAdmin)
python seed.py

# Run development server
uvicorn main:app --reload

# Run tests
pytest -q

# Run specific test file
pytest tests/test_file_name.py

# Run specific test class or function
pytest tests/test_file_name.py::TestClassName::test_function_name

# Lint with ruff
ruff check .

# Format with black
black .

# Check type hints
mypy backend/
```

### Frontend (run from `dms-app/` directory)

```bash
# Install dependencies
npm install

# Start development server (proxies /api to backend :8000)
npm run dev

# Build production bundle
npm run build

# Lint TypeScript/ESLint
npm run lint
```

---

## High-Level Architecture

This is a **Document Management System (DMS)** with two main components:

### Backend (`backend/`)

- **Framework**: FastAPI + SQLModel (ORM) with PostgreSQL in production
- **Auth**: JWT access + refresh tokens via `python-jose`
- **Password hashing**: bcrypt/argon2 via `passlib`
- **API structure**: REST under `/api/v1` with versioned routers
- **Middleware stack** (outermost → innermost):
  1. CORS (browser access)
  2. HTTPS enforcement
  3. Rate limiting (spec 31)
  4. Audit logging
  5. RBAC authorization
  6. Router endpoints
- **Database**: SQLModel/ORM migrations via Alembic
- **Key modules**: auth, users, documents, workflow, workflow-instances, signatures, memos, correspondence, categories, directories, storage, backups, db-backups, antivirus, company-profile, rag

### Frontend (`dms-app/`)

- **Framework**: React + TypeScript + Vite
- **API client**: `apiClient` from `./client` (baseURL `/api/v1`)
- **Build**: `npm run build` (tsc + vite build)
- **Styling**: Tailwind CSS via `@tailwind` directives in `index.css`

### Data Flow

```
Frontend (React/Vite) → HTTPS → CORS → Rate Limit → Audit → RBAC → API Routes → DB (PostgreSQL)
```

---

## Code Style & Conventions

### Python (backend)

- Python 3.11+, PEP8, snake_case
- Type hints for all public functions
- FastAPI endpoints must declare request/response models
- Business logic stays out of routers; use service helpers
- Use async routes when calling external APIs
- Use SQLModel / SQLAlchemy parameterized queries only
- Centralized exception handling in `core/exceptions.py`
- Structured JSON logging with correlation IDs
- Keep filenames lowercase for new modules

### TypeScript/React (frontend)

- 2-space indentation
- PascalCase components, camelCase hooks/stores
- Tailwind CSS utilities
- ESLint with React recommendations
- Type checking is part of `npm run build`

### File Organization (per module)

| Module | Typical Contents |
|--------|-----------------|
| `models.py` | SQLModel + read schemas |
| `schemas.py` | Write schemas (optional) |
| `service.py` | Class-based, takes `Session` |
| `router.py` | Thin — business logic in service |

---

## Spec-Driven Workflow

Features are numbered steps. Specs live in `specs/` directory (older `feature_*`/`instruction_*` files are legacy). Use `/create-spec` (`.opencode/commands/create-spec.md`) to scaffold the next one with required structure:

- Overview
- Depends on
- Routes
- Database changes
- Files to change
- Files to create
- New dependencies
- Rules for implementation
- Definition of done

Check `specs/` for the highest number before starting new work. Do not create a `plans/` directory.

---

## Known Baseline Failures

The test suite has 2 known constant failures (do not chase as regressions):

- `test_workflow.py::TestApprovalActionService::test_parallel_step_any_approve_completes`
- `test_workflow_company.py::TestSuperAdminCategoryRestrictions::test_superadmin_cannot_modify_category_ids`

Recent healthy runs: `2 failed, 686 passed`.

Before declaring tests done, target a file/class but budget ~20 min for a full run.

---

## Commands Summary

| Purpose | Command |
|---------|---------|
| Install deps (backend) | `pip install -r requirements.txt` |
| Apply migrations | `alembic upgrade head` |
| Seed data | `python seed.py` |
| Run backend dev server | `uvicorn main:app --reload` |
| Run tests | `pytest -q` |
| Lint | `ruff check .` |
| Format | `black .` |
| Install deps (frontend) | `cd dms-app && npm install` |
| Run frontend dev | `cd dms-app && npm run dev` |
| Build frontend | `cd dms-app && npm run build` |
| Lint frontend | `cd dms-app && npm run lint` |

---

## Critical Gotchas (from AGENTS.md)

### DB / Startup Invariant

- `main.py`'s lifespan calls `create_db_and_tables()` when `DEBUG=True`, silently bypassing Alembic. It only builds tables from SQLModel metadata — **will not apply column adds to existing tables**. Production runs `DEBUG=false` + `alembic upgrade head` only.

### Enum Columns Migration Trap

- Migration `server_default` must use the enum's `.name` (UPPERCASE), not `.value`. SQLModel maps `field: SomeStrEnum` to `sa.Enum`, which writes and expects the member's name. Lowercase defaults survive unnoticed until something inserts relying on the default.

### Company Scoping (cross-cutting, easiest to break)

- `Company` is the tenancy boundary; `users`, `categories`, `correspondences` have `company_id` FK.
- **ADMIN** auto-scoped to `current_user.company_id`; client-supplied `company_id` ignored.
- **SUPERADMIN** passes authorization guards but denied at service layer for mutations (403); reads need explicit `company_id` query param.
- `Company.short_name` must match `[A-Za-z0-9_-]+`; used as storage namespace.

### RBAC: Two Layers

1. `middleware/rbac.py` `ROUTE_PERMISSION_MAP` maps `(HTTP_METHOD, path_prefix)` → `PermissionAction`, matched by **longest prefix**.
2. Per-endpoint `dependencies=[Depends(require_permission(PermissionAction.X))]` in the router.

Do not invent permission verbs — matrix is fixed: `view`, `download`, `create`, `update`, `delete`.

### Auth & User Injection

- `core/dependencies.py` provides: `CurrentUser`, `AdminUser`, `AdminOnlyUser`, `SuperAdminUser`, `require_permission`.
- JWT access + refresh via `core/security.py`; `main.py` rewrites OpenAPI security to plain `HTTPBearer`.

### Audit Trail

- `AuditService.log_event()` in `audit/service.py` is the single audit sink. Opens its own `Session(engine)` so logs commit even when caller rolls back, and never raises. Call it after every significant mutation in a service. Audit records are immutable.

### Directory Navigation Access (three tiers — do not collapse)

- **Direct access** (`ensure_directory_access`, `ensure_category_access`): Required for ALL writes and document detail/view/download.
- **Navigation access** (`can_navigate_directory` / `ensure_directory_read_access`): Read-only traversal of a parent with ≥1 accessible descendant.
- **Category metadata** (`ensure_category_read_access`): Directory-grant users may read a category holding one of their grants.

Non-admin denials return **404, not 403** (oracle avoidance).

### Stored Path Values

- `storage_path` values are **company-relative and POSIX** (`uploads/<category_id>/<directory_id>/<file>`).
- Rows written on Windows hold backslashes, which are literal filename characters on Linux — resolver normalizes `\` → `/`.
- Always resolve through `documents/utils.py::resolve_storage_path(relative_path, company)` — never `STORAGE_ROOT / relative_path` by hand.

### Rate Limiting (spec 31)

- In-process token buckets per `(rule, client_ip)` (no Redis; single uvicorn worker).
- Rules: `auth` = 10 req/window on `/api/v1/auth/login`, `default` = 600 req/window on `/api/v1`.
- Skips `OPTIONS`, anything outside `/api/v1` (`/health`, `/docs`), and everything when `RATE_LIMIT_ENABLED=false`.
- Rejection = **429 + `Retry-After` + JSON `detail`**.

### Azure AD

- Company-scoped and database-driven — **no global `.env` fallback**.
- Config lives on `Company` (`azure_client_id`, `azure_client_secret`, `azure_tenant_id`, `azure_enabled`, `azure_default_role_name`).
- Managed via `/api/v1/companies/{id}/azure-config` (secret is write-only).
- `GET /azure/login?company_id=<id>` requires the company and validates it server-side.

### Test Notes

- Tests use SQLite in-memory (`sqlite://` + `StaticPool`).
- `conftest.py` patches multiple modules' `engine` at import time: `core.database`, `middleware.rbac`, `middleware.audit`, `notifications.tasks`, `backups.scheduler`, `db_backups.scheduler`.
- Schedulers and rate limiting are disabled in tests via monkeypatched settings.
- SMTP is disabled in tests (`SMTP_HOST=""`).
- `pg_dump` path pointed at non-existent binary; tests that need a dump monkeypatch `db_backups.service._run_pg_dump`.

---

## RAG (Retrieval-Augmented Generation) - Spec 38

### Backend (`backend/rag/`)

| File | Purpose |
|------|---------|
| `router.py` | 3 endpoints: `POST /rag/query`, `GET /rag/history`, `DELETE /rag/history/{id}` |
| `schemas.py` | Request/response models (RagQueryRequest, RagQueryResponse, RagSource) |
| `models.py` | SQLModel tables: `RagQuery` (history), `DocumentChunk` (FAISS vectors) |
| `service.py` | Main orchestration - query execution, history, document indexing |
| `index_service.py` | FAISS index management with in-memory caching, fingerprint-based invalidation |
| `graph.py` | LangGraph compilation with `rag_tool` for authorized retrieval |
| `provider.py` | Google API key validation (never exposes keys) |

### Key Features

1. **Company-scoped isolation** - Each company has its own FAISS index at `RAG_INDEX_ROOT/{short_name}/`
2. **Authorization-aware retrieval** - Uses existing DMS access controls:
   - Category grants (`UserCategoryLink`)
   - Directory grants (including ancestor traversal)
   - User-level restrictions (`DocumentUserLevelLink`)
3. **Embedding fingerprinting** - Prevents mixing vectors from different models/providers
4. **Caching** - In-memory FAISS cache keyed by `(company_id, embedding_fingerprint)`
5. **Safe error handling**:
   - Empty retrieval → "I could not find an answer..." fallback
   - Provider failures → 503 (never exposes keys/stack traces)
   - Blank API key → 503 config error
6. **Document indexing** - Auto-indexes PDF documents on upload (via `index_document` in service)

### Frontend (`dms-app/src/pages/RagChatPage.tsx`)

- Clean chat interface with message bubbles
- Example questions to get started
- Source citations with links to documents (`/documents/{id}`)
- Loading spinner, error handling with retry button
- Privacy notice: "Answers use only documents you can access"

### Configuration (`backend/core/config.py`)

```python
RAG_INDEX_ROOT: str = "rag_index_data"
GOOGLE_API_KEY: str = ""                    # Must be set in .env
RAG_EMBEDDING_PROVIDER: str = "google"
RAG_CHAT_MODEL: str = "gemini-3.8-flash"
RAG_EMBEDDING_MODEL: str = "gemini-embedding-2"
RAG_RETRIEVAL_FETCH_K: int = 20            # Over-fetch for authorization filtering
RAG_RETRIEVAL_FINAL_K: int = 4             # Final context documents
RAG_CHUNK_SIZE: int = 1000
RAG_CHUNK_OVERLAP: int = 200
RAG_MAX_EXTRACTION_CHARS: int = 200000
RAG_MAX_CHUNKS_PER_DOC: int = 500
RAG_CONTEXT_MAX_CHARS: int = 2000
```

### Tests (`backend/tests/test_rag.py`)

Comprehensive test suite covering:
- Model/fingerprint configuration
- Company isolation (other-company docs never contribute)
- Access control (category/directory grants, user levels)
- Empty retrieval → no-answer fallback without LLM call
- Provider failures → 503
- Cache reuse (avoids repeated disk loads)
- API key handling (empty, AQ.*, AIza.* prefixes)
- Index persistence/staleness detection

---

## Deployment

**Production is not Docker**: `dms-backend.service` (systemd unit, uvicorn on 127.0.0.1:8000) + `dms.conf` (nginx TLS terminating).

- `docker-compose.yml` is **stale** — builds `./backend` and `./frontend` which do not exist.
- **Production Docker Compose**: `compose.prod.yaml` — fixed production compose file. Uses `env_file: .env.prod`.
- **Docker Swarm**: `compose.prod.swarm.yaml` — Swarm-mode compose with secrets-based configuration and overlay network. Requires external secrets for `database_url`, `jwt_secret_key`, `gunicorn_workers`.
- TLS via Let's Encrypt/bootstrap with `scripts/tls/install_tls.sh`.
- Manual deploy script: `deploy.sh` (run on server, does git reset --hard, migrations, gunicorn restart).

---

## Commits

- Short imperative subjects in repo's existing style (e.g. `Implemented Reply correspondence lifecycle-v1`).
- End git commit messages with: `Co-Authored-By: Claude Code <noreply@anthropic.com>`
- End pull request descriptions with: `🤖 Generated with [Claude Code](https://claude.com/claude-code)`

---

## Environment Files

- `.env.example` - Documents required variables (currently only `GOOGLE_API_KEY`, `RAG_CHAT_MODEL`, `RAG_EMBEDDING_MODEL`)
- `.env` - Local development overrides
- Settings loaded from: repo root `.env` → app root `.env` → working dir `.env` (pydantic-settings priority)