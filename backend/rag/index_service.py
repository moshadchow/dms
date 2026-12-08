import json
import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional

from langchain_community.vectorstores import FAISS
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_google_genai._common import GoogleGenerativeAIError
from sqlalchemy import func
from sqlmodel import Session, select

from core.config import APP_ROOT, settings
from rag.models import DocumentChunk
from rag.provider import require_google_api_key

logger = logging.getLogger("dms.rag")

_INDEX_LOCKS: Dict[int, threading.RLock] = {}
_GLOBAL_LOCK = threading.RLock()
# In-memory FAISS cache keyed by (company_id, embedding_fingerprint).
# Avoids reloading/re-deserializing the index from disk on every query.
_INDEX_CACHE: Dict[tuple, object] = {}


def _cache_key(company_id: int, fingerprint: str) -> tuple:
    return (company_id, fingerprint)


def _cache_get(company_id: int, fingerprint: str) -> Optional[object]:
    return _INDEX_CACHE.get(_cache_key(company_id, fingerprint))


def _cache_put(company_id: int, fingerprint: str, vs: object) -> None:
    _INDEX_CACHE[_cache_key(company_id, fingerprint)] = vs


def _cache_invalidate(company_id: int, fingerprint: Optional[str] = None) -> None:
    if fingerprint is None:
        for key in list(_INDEX_CACHE.keys()):
            if key[0] == company_id:
                _INDEX_CACHE.pop(key, None)
    else:
        _INDEX_CACHE.pop(_cache_key(company_id, fingerprint), None)


def _company_lock(company_id: int) -> threading.RLock:
    with _GLOBAL_LOCK:
        if company_id not in _INDEX_LOCKS:
            _INDEX_LOCKS[company_id] = threading.RLock()
        return _INDEX_LOCKS[company_id]


def _rag_root() -> Path:
    root = Path(settings.RAG_INDEX_ROOT)
    if not root.is_absolute():
        root = APP_ROOT / root
    root.mkdir(parents=True, exist_ok=True)
    return root


def _company_dir(company_short_name: str) -> Path:
    # short name validation assumed already done by caller
    root = _rag_root()
    target = (root / company_short_name).resolve()
    if root not in target.parents and target != root:
        raise ValueError("invalid company index path")
    target.mkdir(parents=True, exist_ok=True)
    return target


class RagIndexService:
    def __init__(self, session: Session):
        self.session = session

    def _embedding_model_name(self) -> str:
        name = settings.RAG_EMBEDDING_MODEL
        if name.startswith("models/"):
            return name
        return f"models/{name}"

    def _embedding_fingerprint(self) -> str:
        return f"{settings.RAG_EMBEDDING_PROVIDER}:{self._embedding_model_name()}"

    _EMBEDDINGS: Optional[GoogleGenerativeAIEmbeddings] = None

    def _embeddings(self) -> GoogleGenerativeAIEmbeddings:
        # Lazily construct the Gemini embeddings client so migrations and test
        # imports never require a live API key. A blank/whitespace key raises a
        # safe configuration error; otherwise the key is passed straight to
        # Google, which decides validity.
        if self._EMBEDDINGS is None:
            self._EMBEDDINGS = GoogleGenerativeAIEmbeddings(
                model=self._embedding_model_name(),
                google_api_key=require_google_api_key(),
            )
        return self._EMBEDDINGS

    def _meta_path(self, d: Path) -> Path:
        return d / "embedding_meta.json"

    def _write_embedding_meta(self, d: Path, expected_chunk_count: int) -> None:
        try:
            self._meta_path(d).write_text(
                json.dumps(
                    {
                        "embedding_fingerprint": self._embedding_fingerprint(),
                        "expected_chunk_count": expected_chunk_count,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _stored_fingerprint(self, d: Path) -> Optional[str]:
        try:
            meta = json.loads(self._meta_path(d).read_text(encoding="utf-8"))
            return meta.get("embedding_fingerprint")
        except Exception:
            return None

    def _stored_expected_count(self, d: Path) -> Optional[int]:
        try:
            meta = json.loads(self._meta_path(d).read_text(encoding="utf-8"))
            value = meta.get("expected_chunk_count")
            return int(value) if value is not None else None
        except Exception:
            return None

    def _count_chunks(self, company_id: int) -> int:
        return int(
            self.session.exec(
                select(func.count(DocumentChunk.id)).where(
                    DocumentChunk.company_id == company_id
                )
            ).one()
        )

    def rebuild_company_index(self, company_id: int, company_short_name: str):
        with _company_lock(company_id):
            fingerprint = self._embedding_fingerprint()
            # Invalidate any stale cached index for this company before rebuilding.
            _cache_invalidate(company_id)
            chunks = self.session.exec(select(DocumentChunk).where(DocumentChunk.company_id == company_id)).all()
            texts = [c.content for c in chunks]
            metadatas = [{"company_id": c.company_id, "document_id": c.document_id, "chunk_id": c.id, "chunk_index": c.chunk_index, "source_page": c.source_page} for c in chunks]
            d = _company_dir(company_short_name)
            if not texts:
                # remove index files
                for f in d.glob("*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                return
            try:
                vs = FAISS.from_texts(texts, self._embeddings(), metadatas=metadatas)
            except GoogleGenerativeAIError as e:
                # API quota exhausted, authentication failure, or other provider error.
                # Log safely without exposing PII, clean up any partial state.
                logger.warning(
                    "RAG embedding failed company_id=%s error=%s",
                    company_id,
                    type(e).__name__,
                )
                # Clean up partial/corrupt index files if any exist
                for f in d.glob("*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                _cache_invalidate(company_id)
                return
            except Exception as e:
                # Catch-all for any other unexpected errors during embedding.
                # Prevents crashes from network issues, rate limiting, etc.
                logger.warning(
                    "RAG rebuild unexpected error company_id=%s error=%s",
                    company_id,
                    type(e).__name__,
                )
                for f in d.glob("*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                _cache_invalidate(company_id)
                return
            vector_count = len(vs.index_to_docstore_id)
            if vector_count != len(chunks):
                # Never persist a partial index: a mismatch means the provider
                # returned fewer embeddings than chunks. Fail loudly so the
                # caller can surface it instead of silently serving a stale index.
                logger.error(
                    "RAG rebuild vector/chunk mismatch company_id=%s vectors=%d chunks=%d",
                    company_id,
                    vector_count,
                    len(chunks),
                )
                raise RuntimeError(
                    "RAG embedding count mismatch: "
                    f"{vector_count} vectors for {len(chunks)} chunks"
                )
            vs.save_local(str(d))
            self._write_embedding_meta(d, len(chunks))
            _cache_put(company_id, fingerprint, vs)

    def remove_document(self, company_id: int, company_short_name: str, document_id: int):
        # rebuild is simplest safe approach
        self.rebuild_company_index(company_id, company_short_name)

    def add_document_chunks(self, company_id: int, company_short_name: str, chunks: List[DocumentChunk]):
        # rebuild after upsert of chunks
        self.rebuild_company_index(company_id, company_short_name)

    def load_index(self, company_id: int, company_short_name: str):
        with _company_lock(company_id):
            d = _company_dir(company_short_name)
            fingerprint = self._embedding_fingerprint()

            # Return the cached index when it matches the configured fingerprint,
            # avoiding a disk reload/re-deserialization on every query.
            cached = _cache_get(company_id, fingerprint)
            if cached is not None:
                return cached

            faiss_path = d / "index.faiss"
            needs_rebuild = True
            if faiss_path.exists():
                stored = self._stored_fingerprint(d)
                if stored == fingerprint:
                    # Fingerprint matches, but the index may still be stale if a
                    # prior rebuild failed after chunks were committed. Compare
                    # the recorded chunk count to the DB; rebuild on mismatch.
                    expected = self._stored_expected_count(d)
                    if expected is None:
                        needs_rebuild = False
                    else:
                        db_count = self._count_chunks(company_id)
                        if expected != db_count:
                            logger.warning(
                                "RAG index stale company_id=%s expected=%d db=%d",
                                company_id,
                                expected,
                                db_count,
                            )
                            needs_rebuild = True
                        else:
                            needs_rebuild = False
            if needs_rebuild:
                # Invalidate a stale/corrupt/indexed-with-another-provider index.
                # Never mix OpenAI and Gemini vectors in the same index; never
                # fall back to another company or a global index. Rebuild from
                # that company's authorized document_chunks instead.
                for f in d.glob("*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                self.rebuild_company_index(company_id, company_short_name)
                cached = _cache_get(company_id, fingerprint)
                if cached is not None:
                    return cached
                # No chunks for this company: rebuild produced no index. Return
                # None so callers treat it as empty retrieval instead of trying
                # to load a non-existent index.faiss (which raises).
                return None
            try:
                vs = FAISS.load_local(str(d), self._embeddings(), allow_dangerous_deserialization=True)
                _cache_put(company_id, fingerprint, vs)
                return vs
            except (GoogleGenerativeAIError, Exception) as e:
                # API errors may occur during embeddings initialization in load_local.
                # Clean up and return None to trigger no-answer fallback.
                logger.warning(
                    "RAG load_index failed company_id=%s error=%s",
                    company_id,
                    type(e).__name__,
                )
                # Clean up corrupt index files
                for f in d.glob("*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                _cache_invalidate(company_id)
                return None
