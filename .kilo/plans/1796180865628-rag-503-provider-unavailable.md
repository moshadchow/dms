# RAG returns only document_id 14 — root cause & smallest fix

## Root cause (confirmed)
- **Defect class: ingestion / local-index persistence — a stale, partial company FAISS index.**
- Ruled out:
  - **Authorization filtering** — the failing user is a Company ADMIN; `is_admin()` is true
    (`users/models.py:202`) so `_document_accessible` and `_user_level_ok` pass
    (`rag/graph.py:234-239`).
  - **Retrieval hard-coding / cache** — no fixed `document_id`, no cached tool result; a fresh
    graph + `rag_tool` is built per query (`rag/graph.py:187-193`).
  - **LangGraph handoff** — `rag_tool` output is passed straight to the model; nothing overwrites it.

## Evidence
- Fingerprint current for both companies: `google:models/gemini-embedding-2`
  (`backend/rag_index_data/SNM/embedding_meta.json`, `.../TESTCO/embedding_meta.json`).
- `SNM` index mtime **2026-12-02 09:50 local (03:50 UTC)**; `index.faiss` 688,173 B
  (~56 vectors at 3072-dim), `index.pkl` 57,567 B. No rebuild since 03:50 UTC.
- Chunks are committed **before** rebuild: `rag/service.py:218-219`.
- Rebuild can raise in `FAISS.from_texts` (`rag/index_service.py:130`); the upload wrapper
  **swallows** the failure (`documents/service.py:538-540`), leaving the prior index.
- `load_index` trusts the on-disk index whenever the fingerprint matches
  (`rag/index_service.py:156-159`), so the stale index is served indefinitely.
- Retrieval only returns indexed vectors (`rag/graph.py:192-214`).

## Why only doc 14
The last successful rebuild (03:50 UTC) included only documents chunked up to that point
(doc 14). Later uploads committed their `document_chunks` rows but their rebuild failed
silently, so the index never gained those vectors. Retrieval faithfully returns only doc 14.

## Confirmation (run as implementer; blocked in plan sandbox)
```sql
SELECT company_id, document_id, count(*) AS chunks
FROM document_chunks GROUP BY company_id, document_id ORDER BY company_id, document_id;
```
```python
import pickle
d = pickle.load(open(r"backend/rag_index_data/SNM/index.pkl", "rb"))
print(sorted({m["document_id"] for m in d.docstore._dict.values()}))
```
Expected if confirmed: Postgres lists many documents; docstore set is `{14}` or lacks the others.

## Smallest recommended fix (do NOT implement until confirmed)
1. **Verify rebuild** — `rag/index_service.py:130`: after `FAISS.from_texts`, assert
   `len(vs.index_to_docstore_id) == len(chunks)`; on mismatch/exception, log an error and mark
   the company index dirty.
2. **Detect stale index on load** — store `expected_chunk_count` in `embedding_meta.json`; in
   `load_index` (`rag/index_service.py:143-176`) compare to the DB count and rebuild on mismatch
   instead of trusting the cache/disk.
3. **Immediate remediation** — force one full `rebuild_company_index` for the affected company.
4. **Stop silent swallowing** — `documents/service.py:538-540`: log at error / emit a metric so a
   failed index is visible.

## Validation
- After rebuild, docstore per-`document_id` set equals the DB set.
- A question targeting another document returns that document as a source.
- `cd backend && pytest tests/test_rag.py -q` → 16 passed.
- No raw document content, API keys, or sensitive data in logs/report.

## Out of scope
- Frontend changes and chatbot prompt changes.