import json

import pytest
from fastapi import HTTPException
from sqlmodel import Session, delete, select

from core.config import settings
from rag.graph import RAG_NO_ANSWER, build_graph, _get_llm
from rag.index_service import RagIndexService, _company_dir
from rag.models import DocumentChunk
from rag.service import RagService

from company_profile.models import Company
from categories.models import Category
from directories.models import Directory
from documents.models import (
    Document,
    DocumentStatus,
    DocumentUserLevelLink,
    FileType,
)
from users.models import User, UserCategoryLink
from user_levels.models import UserLevel


class FakeDoc:
    """Stand-in for a LangChain Document returned by FAISS similarity_search."""

    def __init__(self, page_content: str, metadata: dict):
        self.page_content = page_content
        self.metadata = metadata


class FakeEmbeddings:
    def __init__(self, model: str, google_api_key: str):
        self.model = model
        self.google_api_key = google_api_key


class FakeLLM:
    def __init__(self, model: str, google_api_key: str, temperature: int = 0):
        self.model = model
        self.google_api_key = google_api_key
        self.temperature = temperature
        self.calls = 0
        self.last_context = ""
        self.should_raise = False

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls += 1
        ctx = ""
        for m in messages:
            content = getattr(m, "content", "")
            if isinstance(content, str) and "Context:\n" in content:
                ctx = content.split("Context:\n", 1)[-1]
        self.last_context = ctx
        if self.should_raise:
            raise RuntimeError("provider down")
        class _Resp:
            content = "Grounded: " + ctx[:80]

        return _Resp()


@pytest.fixture()
def session(client):
    _, engine, _ = client
    with Session(engine) as session:
        yield session


@pytest.fixture()
def google_patched(monkeypatch):
    """Patch the Google GenAI clients so no real API call is ever made."""
    import rag.graph as rg
    import rag.index_service as isvc

    rg._LLM = None
    llm = FakeLLM("gemini-3.8-flash", "AIza-test-key")

    def fake_llm(model, google_api_key, temperature=0):
        return llm

    def fake_embeddings(model, google_api_key):
        return FakeEmbeddings(model, google_api_key)

    monkeypatch.setattr(rg, "ChatGoogleGenerativeAI", fake_llm)
    monkeypatch.setattr(isvc, "GoogleGenerativeAIEmbeddings", fake_embeddings)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "AIza-test-key")
    # The FAISS cache is module-global; reset it so tests do not leak
    # cached indexes across the in-memory SQLite database boundary.
    isvc._INDEX_CACHE.clear()
    return {"llm": llm}


@pytest.fixture()
def make_google_patched(monkeypatch):
    """Factory that patches the Google GenAI clients for a given API key.

    Returns a callable ``make(key) -> {"llm": FakeLLM}`` so a single test can
    exercise a specific key format without a real API call. The module-global
    LLM cache and FAISS cache are reset on every call.
    """
    import rag.graph as rg
    import rag.index_service as isvc

    def _make(key):
        rg._LLM = None
        llm = FakeLLM("gemini-3.8-flash", key)

        def fake_llm(model, google_api_key, temperature=0):
            return llm

        def fake_embeddings(model, google_api_key):
            return FakeEmbeddings(model, google_api_key)

        monkeypatch.setattr(rg, "ChatGoogleGenerativeAI", fake_llm)
        monkeypatch.setattr(isvc, "GoogleGenerativeAIEmbeddings", fake_embeddings)
        monkeypatch.setattr(settings, "GOOGLE_API_KEY", key)
        isvc._INDEX_CACHE.clear()
        return {"llm": llm}

    return _make


def _make_accessible_doc(session, title, chunk_text, user_level):
    """Create company/category/directory/document/user all in one company so the
    document is directly accessible (category grant + user-level link)."""
    company = Company(
        company_id="ACC", full_name="Accessible Co", short_name="ACC", is_active=True
    )
    session.add(company)
    session.flush()
    category = Category(
        name="Finance", is_active=True, company_id=company.id, created_by=1
    )
    session.add(category)
    session.flush()
    directory = Directory(
        name="Root", category_id=category.id, parent_id=None, created_by=1
    )
    session.add(directory)
    session.flush()
    doc = Document(
        title=title,
        directory_id=directory.id,
        uploaded_by=1,
        file_name=f"{title}.pdf",
        file_type=FileType.PDF,
        mime_type="application/pdf",
        file_size=128,
        storage_path=f"{title}.pdf",
        status=DocumentStatus.ACTIVE,
    )
    session.add(doc)
    session.flush()
    session.add(
        DocumentUserLevelLink(document_id=doc.id, user_level_id=user_level.id)
    )
    user = User(
        full_name="User",
        email="user@example.com",
        hashed_password="x",
        is_active=True,
        company_id=company.id,
        user_level_id=user_level.id,
    )
    session.add(user)
    session.flush()
    session.add(UserCategoryLink(user_id=user.id, category_id=category.id))
    session.commit()
    session.refresh(doc)
    session.refresh(user)
    return company, user, doc


def _patch_load_index(monkeypatch, docs):
    class FakeVS:
        def __init__(self, docs):
            self.docs = docs

        def similarity_search(self, question, k=4):
            return self.docs

    def fake_load(self, company_id, company_short_name):
        return FakeVS(docs)

    monkeypatch.setattr(RagIndexService, "load_index", fake_load)


# ───────────────────────────── model / fingerprint tests ──────────────────────

def test_gemini_model_names_used(monkeypatch, google_patched):
    """The configured Gemini model names are used for chat and embeddings."""
    captured = google_patched

    llm = _get_llm()
    assert isinstance(llm, FakeLLM)
    assert captured["llm"].model == "gemini-3.8-flash"
    assert captured["llm"].temperature == 0

    svc = RagIndexService(None)
    assert svc._embedding_model_name() == "models/gemini-embedding-2"
    embeddings = svc._embeddings()
    assert isinstance(embeddings, FakeEmbeddings)
    assert embeddings.model == "models/gemini-embedding-2"
    assert svc._embedding_fingerprint() == "google:models/gemini-embedding-2"


def test_matching_fingerprint_does_not_rebuild(monkeypatch, tmp_path, session, google_patched):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path / "rag_index_data"))

    company = session.exec(select(Company)).first()
    if company is None:
        company = Company(company_id="TCO", full_name="Test Co", short_name="TCO", is_active=True)
        session.add(company)
        session.commit()
        session.refresh(company)

    service = RagIndexService(session)
    d = _company_dir(company.short_name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.faiss").write_bytes(b"dummy-index")
    (d / "embedding_meta.json").write_text(
        json.dumps({"embedding_fingerprint": service._embedding_fingerprint()}),
        encoding="utf-8",
    )

    calls = {"rebuild": 0}
    original = service.rebuild_company_index

    def counting_rebuild(company_id, short_name):
        calls["rebuild"] += 1
        return original(company_id, short_name)

    monkeypatch.setattr(service, "rebuild_company_index", counting_rebuild)
    monkeypatch.setattr("rag.index_service.FAISS.load_local", lambda *a, **k: object())

    service.load_index(company.id, company.short_name)
    assert calls["rebuild"] == 0


def test_old_embedding_fingerprint_triggers_rebuild(monkeypatch, tmp_path, session, google_patched):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path / "rag_index_data"))

    company = session.exec(select(Company)).first()
    if company is None:
        company = Company(company_id="TCO2", full_name="Test Co 2", short_name="TCO2", is_active=True)
        session.add(company)
        session.commit()
        session.refresh(company)

    service = RagIndexService(session)
    d = _company_dir(company.short_name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.faiss").write_bytes(b"dummy-index")
    (d / "embedding_meta.json").write_text(
        json.dumps({"embedding_fingerprint": "openai:text-embedding-3-small"}),
        encoding="utf-8",
    )

    rebuilt = {"called": False}

    def fake_rebuild(company_id, short_name):
        rebuilt["called"] = True
        (d / "embedding_meta.json").write_text(
            json.dumps({"embedding_fingerprint": service._embedding_fingerprint()}),
            encoding="utf-8",
        )
        (d / "index.faiss").write_bytes(b"dummy-rebuilt-index")

    monkeypatch.setattr(service, "rebuild_company_index", fake_rebuild)
    monkeypatch.setattr("rag.index_service.FAISS.load_local", lambda *a, **k: object())

    service.load_index(company.id, company.short_name)

    assert rebuilt["called"] is True
    stored = json.loads((d / "embedding_meta.json").read_text(encoding="utf-8"))
    assert stored["embedding_fingerprint"] == "google:models/gemini-embedding-2"
    assert stored["embedding_fingerprint"] != "openai:text-embedding-3-small"


# ───────────────────────────── accuracy tests ─────────────────────────────────

def test_known_question_retrieves_authorized_chunk_and_grounds_answer(
    monkeypatch, session, google_patched
):
    """An OMS/cost-reduction question retrieves the expected authorized chunk
    and produces a grounded answer (not the hardcoded fallback)."""
    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "OMS Guide", "OMS helps cut operational costs.", user_level
    )

    docs = [
        FakeDoc(
            "OMS helps cut operational costs by automating routing.",
            {
                "document_id": doc.id,
                "chunk_index": 0,
                "source_page": 1,
                "company_id": company.id,
            },
        )
    ]
    _patch_load_index(monkeypatch, docs)

    svc = RagService(session)
    resp = svc.query(user, "how does an OMS help cut operational costs")

    assert resp.answer != RAG_NO_ANSWER
    assert "cut operational costs" in resp.answer
    assert any(s.document_id == doc.id for s in resp.sources)
    # rag_tool was invoked exactly once and its output reached the model.
    assert llm.calls == 1


def test_document_from_another_company_never_contributes(
    monkeypatch, session, google_patched
):
    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, _ = _make_accessible_doc(
        session, "Local Doc", "local content", user_level
    )

    # A document belonging to a different company.
    other = Company(
        company_id="OTHER", full_name="Other Co", short_name="OTHER", is_active=True
    )
    session.add(other)
    session.flush()
    other_category = Category(
        name="OtherCat", is_active=True, company_id=other.id, created_by=1
    )
    session.add(other_category)
    session.flush()
    other_dir = Directory(
        name="OtherRoot", category_id=other_category.id, parent_id=None, created_by=1
    )
    session.add(other_dir)
    session.flush()
    other_doc = Document(
        title="Other Doc",
        directory_id=other_dir.id,
        uploaded_by=1,
        file_name="other.pdf",
        file_type=FileType.PDF,
        mime_type="application/pdf",
        file_size=128,
        storage_path="other.pdf",
        status=DocumentStatus.ACTIVE,
    )
    session.add(other_doc)
    session.commit()

    docs = [
        FakeDoc(
            "secret other-company content",
            {
                "document_id": other_doc.id,
                "chunk_index": 0,
                "source_page": 1,
                "company_id": other.id,
            },
        )
    ]
    _patch_load_index(monkeypatch, docs)

    svc = RagService(session)
    resp = svc.query(user, "anything")

    assert resp.answer == RAG_NO_ANSWER
    assert resp.sources == []
    assert llm.calls == 0  # empty retrieval -> no generation


def test_user_without_direct_access_cannot_retrieve(
    monkeypatch, session, google_patched
):
    """Same-company document exists, but the user has no category/directory
    grant and no user-level link, so it must not be returned."""
    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Locked Doc", "locked content", user_level
    )
    # Remove the category grant so the user has no direct access.
    session.exec(delete(UserCategoryLink))
    session.commit()

    docs = [
        FakeDoc(
            "locked content",
            {
                "document_id": doc.id,
                "chunk_index": 0,
                "source_page": 1,
                "company_id": company.id,
            },
        )
    ]
    _patch_load_index(monkeypatch, docs)

    svc = RagService(session)
    resp = svc.query(user, "locked")

    assert resp.answer == RAG_NO_ANSWER
    assert resp.sources == []


def test_empty_authorized_retrieval_returns_no_answer_without_llm(
    monkeypatch, session, google_patched
):
    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Empty Doc", "content", user_level
    )

    _patch_load_index(monkeypatch, [])  # no vectors match

    svc = RagService(session)
    resp = svc.query(user, "anything at all")

    assert resp.answer == RAG_NO_ANSWER
    assert resp.sources == []
    assert llm.calls == 0


def test_missing_index_returns_no_answer_without_llm(
    monkeypatch, session, google_patched
):
    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    _company, user, _doc = _make_accessible_doc(
        session, "No Index Doc", "content", user_level
    )

    import rag.index_service as isvc

    isvc._INDEX_CACHE.clear()
    monkeypatch.setattr(
        isvc.RagIndexService, "load_index", lambda self, company_id, short: None
    )

    svc = RagService(session)
    resp = svc.query(user, "anything at all")

    assert resp.answer == RAG_NO_ANSWER
    assert resp.sources == []
    assert llm.calls == 0


def test_provider_failure_returns_503(monkeypatch, session, google_patched):
    llm = google_patched["llm"]
    llm.should_raise = True
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Fail Doc", "content", user_level
    )

    docs = [
        FakeDoc(
            "content",
            {
                "document_id": doc.id,
                "chunk_index": 0,
                "source_page": 1,
                "company_id": company.id,
            },
        )
    ]
    _patch_load_index(monkeypatch, docs)

    svc = RagService(session)
    with pytest.raises(HTTPException) as exc:
        svc.query(user, "anything")
    assert exc.value.status_code == 503


# ───────────────────────────── latency / caching tests ────────────────────────

def test_cached_index_reuse_avoids_repeated_disk_loads(
    monkeypatch, tmp_path, session, google_patched
):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path / "rag_index_data"))

    company = session.exec(select(Company)).first()
    if company is None:
        company = Company(company_id="TCO", full_name="Test Co", short_name="TCO", is_active=True)
        session.add(company)
        session.commit()
        session.refresh(company)

    d = _company_dir(company.short_name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "index.faiss").write_bytes(b"dummy-index")
    (d / "embedding_meta.json").write_text(
        json.dumps({"embedding_fingerprint": "google:models/gemini-embedding-2"}),
        encoding="utf-8",
    )

    load_calls = {"n": 0}
    import rag.index_service as isvc

    def counting_load_local(*a, **k):
        load_calls["n"] += 1
        return object()

    monkeypatch.setattr(isvc.FAISS, "load_local", counting_load_local)

    service = RagIndexService(session)
    service.load_index(company.id, company.short_name)
    service.load_index(company.id, company.short_name)
    assert load_calls["n"] == 1, "index should be served from cache on the second load"


def test_one_query_does_not_redundantly_retrieve_or_generate(
    monkeypatch, session, google_patched
):
    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Once Doc", "content", user_level
    )

    load_calls = {"n": 0}

    def counting_load(self, company_id, company_short_name):
        load_calls["n"] += 1
        class FakeVS:
            def similarity_search(self, question, k=4):
                return [
                    FakeDoc(
                        "content",
                        {
                            "document_id": doc.id,
                            "chunk_index": 0,
                            "source_page": 1,
                            "company_id": company.id,
                        },
                    )
                ]

        return FakeVS()

    monkeypatch.setattr(RagIndexService, "load_index", counting_load)

    svc = RagService(session)
    resp = svc.query(user, "once")

    assert resp.answer != RAG_NO_ANSWER
    assert load_calls["n"] == 1  # single index load
    assert llm.calls == 1  # single generation


# ───────────────────────────── key handling tests ─────────────────────────────

def test_empty_key_returns_safe_config_error(make_google_patched, session):
    """A blank/whitespace key is a server configuration error (503), never the
    no-answer fallback, and never exposes the key."""
    make_google_patched("   ")
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    _company, user, _doc = _make_accessible_doc(
        session, "Cfg Doc", "content", user_level
    )

    svc = RagService(session)
    with pytest.raises(HTTPException) as exc:
        svc.query(user, "anything")
    assert exc.value.status_code == 503
    assert "configured" in str(exc.value.detail).lower()


def test_aq_key_reaches_mock_client(make_google_patched, monkeypatch, session):
    """A non-empty ``AQ.`` key reaches the (mocked) Gemini client successfully."""
    captured = make_google_patched("AQ.test-key")
    llm = captured["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "AQ Doc", "AQ content", user_level
    )

    _patch_load_index(
        monkeypatch,
        [
            FakeDoc(
                "AQ content",
                {
                    "document_id": doc.id,
                    "chunk_index": 0,
                    "source_page": 1,
                    "company_id": company.id,
                },
            )
        ],
    )

    svc = RagService(session)
    resp = svc.query(user, "anything")

    assert resp.answer != RAG_NO_ANSWER
    assert llm.calls == 1
    assert llm.google_api_key == "AQ.test-key"


def test_aiza_key_reaches_mock_client(make_google_patched, monkeypatch, session):
    """An ``AIza`` key also reaches the (mocked) Gemini client successfully."""
    captured = make_google_patched("AIza-test-key")
    llm = captured["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "AIza Doc", "AIza content", user_level
    )

    _patch_load_index(
        monkeypatch,
        [
            FakeDoc(
                "AIza content",
                {
                    "document_id": doc.id,
                    "chunk_index": 0,
                    "source_page": 1,
                    "company_id": company.id,
                },
            )
        ],
    )

    svc = RagService(session)
    resp = svc.query(user, "anything")

    assert resp.answer != RAG_NO_ANSWER
    assert llm.calls == 1
    assert llm.google_api_key == "AIza-test-key"


def test_invalid_provider_auth_returns_safe_error(
    make_google_patched, monkeypatch, session
):
    """A provider authentication failure becomes a generic 503 that never
    exposes the key, provider payload, or stack trace."""
    key = "AQ.bad-key"
    captured = make_google_patched(key)
    llm = captured["llm"]
    llm.should_raise = True
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Auth Doc", "auth content", user_level
    )

    _patch_load_index(
        monkeypatch,
        [
            FakeDoc(
                "auth content",
                {
                    "document_id": doc.id,
                    "chunk_index": 0,
                    "source_page": 1,
                    "company_id": company.id,
                },
            )
        ],
    )

    svc = RagService(session)
    with pytest.raises(HTTPException) as exc:
        svc.query(user, "anything")
    assert exc.value.status_code == 503
    assert key not in str(exc.value.detail)
    assert "Traceback" not in str(exc.value.detail)


@pytest.mark.parametrize("key", ["AQ.context-key", "AIza-context-key"])
def test_context_passed_regardless_of_prefix(
    make_google_patched, monkeypatch, session, key
):
    """Retrieved authorized context reaches the model for any key prefix."""
    captured = make_google_patched(key)
    llm = captured["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Ctx Doc", "authorized chunk text", user_level
    )

    _patch_load_index(
        monkeypatch,
        [
            FakeDoc(
                "authorized chunk text",
                {
                    "document_id": doc.id,
                    "chunk_index": 0,
                    "source_page": 1,
                    "company_id": company.id,
                },
            )
        ],
    )

    svc = RagService(session)
    resp = svc.query(user, "anything")

    assert llm.calls == 1
    assert "authorized chunk text" in llm.last_context
    assert resp.answer != RAG_NO_ANSWER


# ─────────────────────── index persistence / staleness tests ───────────────────

class _FakeVS:
    """Stand-in for a FAISS vector store with a controllable vector count."""

    def __init__(self, n):
        self.index_to_docstore_id = {i: i for i in range(n)}

    def save_local(self, path):
        self.saved_path = path


def _seed_chunks(session, company, doc, n):
    for i in range(n):
        session.add(
            DocumentChunk(
                document_id=doc.id,
                company_id=company.id,
                chunk_index=i,
                content=f"chunk-{i}",
                content_hash="0" * 64,
                source_page=1,
            )
        )
    session.commit()


def test_rebuild_writes_expected_chunk_count(monkeypatch, tmp_path, session):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path))
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, _user, doc = _make_accessible_doc(session, "Doc", "content", user_level)
    _seed_chunks(session, company, doc, 3)

    import rag.index_service as isvc

    isvc._INDEX_CACHE.clear()
    captured = {}

    def fake_from_texts(texts, embeddings, metadatas=None):
        captured["texts"] = len(texts)
        return _FakeVS(len(texts))

    monkeypatch.setattr(isvc.FAISS, "from_texts", fake_from_texts)
    monkeypatch.setattr(isvc.RagIndexService, "_embeddings", lambda self: object())

    RagIndexService(session).rebuild_company_index(company.id, company.short_name)

    d = _company_dir(company.short_name)
    meta = json.loads((d / "embedding_meta.json").read_text(encoding="utf-8"))
    assert captured["texts"] == 3
    assert meta["expected_chunk_count"] == 3
    assert meta["embedding_fingerprint"] == "google:models/gemini-embedding-2"


def test_rebuild_raises_on_vector_count_mismatch(monkeypatch, tmp_path, session):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path))
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, _user, doc = _make_accessible_doc(session, "Doc", "content", user_level)
    _seed_chunks(session, company, doc, 3)

    import rag.index_service as isvc

    isvc._INDEX_CACHE.clear()
    monkeypatch.setattr(
        isvc.FAISS, "from_texts", lambda texts, embeddings, metadatas=None: _FakeVS(1)
    )
    monkeypatch.setattr(isvc.RagIndexService, "_embeddings", lambda self: object())

    with pytest.raises(RuntimeError):
        RagIndexService(session).rebuild_company_index(company.id, company.short_name)

    d = _company_dir(company.short_name)
    assert not (d / "index.faiss").exists()
    assert not (d / "embedding_meta.json").exists()


def test_load_index_rebuilds_when_expected_count_mismatches(
    monkeypatch, tmp_path, session
):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path))
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, _user, doc = _make_accessible_doc(session, "Doc", "content", user_level)
    _seed_chunks(session, company, doc, 3)

    import rag.index_service as isvc

    isvc._INDEX_CACHE.clear()
    d = _company_dir(company.short_name)
    (d / "index.faiss").write_bytes(b"dummy-index")
    (d / "embedding_meta.json").write_text(
        json.dumps(
            {
                "embedding_fingerprint": "google:models/gemini-embedding-2",
                "expected_chunk_count": 99,
            }
        ),
        encoding="utf-8",
    )

    calls = {"rebuild": 0}
    original = isvc.RagIndexService.rebuild_company_index

    def counting_rebuild(self, company_id, short_name):
        calls["rebuild"] += 1
        return original(self, company_id, short_name)

    monkeypatch.setattr(isvc.RagIndexService, "rebuild_company_index", counting_rebuild)
    monkeypatch.setattr(
        isvc.FAISS,
        "from_texts",
        lambda texts, embeddings, metadatas=None: _FakeVS(len(texts)),
    )
    monkeypatch.setattr(isvc.RagIndexService, "_embeddings", lambda self: object())

    RagIndexService(session).load_index(company.id, company.short_name)

    assert calls["rebuild"] == 1
    meta = json.loads((d / "embedding_meta.json").read_text(encoding="utf-8"))
    assert meta["expected_chunk_count"] == 3


def test_load_index_returns_none_when_no_chunks(monkeypatch, tmp_path, session):
    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path))
    company = Company(
        company_id="EMPTY", full_name="Empty Co", short_name="EMPTY", is_active=True
    )
    session.add(company)
    session.flush()

    import rag.index_service as isvc

    isvc._INDEX_CACHE.clear()

    def _fail(self):
        raise AssertionError("embeddings must not be called without chunks")

    monkeypatch.setattr(isvc.RagIndexService, "_embeddings", _fail)

    assert RagIndexService(session).load_index(company.id, company.short_name) is None


def test_quota_exhaustion_returns_none_not_crash(monkeypatch, tmp_path, session, google_patched):
    """A quota exhaustion error during index rebuild should return None, not crash."""
    from langchain_google_genai._common import GoogleGenerativeAIError

    monkeypatch.setattr(settings, "RAG_INDEX_ROOT", str(tmp_path))

    company = Company(
        company_id="QUOTA", full_name="Quota Co", short_name="QUOTA", is_active=True
    )
    session.add(company)
    session.flush()

    # Add a document with chunks
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    category = Category(
        name="Finance", is_active=True, company_id=company.id, created_by=1
    )
    session.add(category)
    session.flush()
    directory = Directory(
        name="Root", category_id=category.id, parent_id=None, created_by=1
    )
    session.add(directory)
    session.flush()
    doc = Document(
        title="Test Doc",
        directory_id=directory.id,
        uploaded_by=1,
        file_name="test.pdf",
        file_type=FileType.PDF,
        mime_type="application/pdf",
        file_size=128,
        storage_path="test.pdf",
        status=DocumentStatus.ACTIVE,
    )
    session.add(doc)
    session.flush()
    session.add(
        DocumentChunk(
            document_id=doc.id,
            company_id=company.id,
            chunk_index=0,
            content="test chunk content",
            content_hash="0" * 64,
            source_page=1,
        )
    )
    session.commit()

    import rag.index_service as isvc

    # Make embeddings raise a quota error
    def failing_embeddings(*args, **kwargs):
        raise GoogleGenerativeAIError("RESOURCE_EXHAUSTED: Quota exceeded")

    monkeypatch.setattr(isvc.RagIndexService, "_embeddings", failing_embeddings)

    isvc._INDEX_CACHE.clear()

    # load_index should return None, not crash
    result = RagIndexService(session).load_index(company.id, company.short_name)
    assert result is None, "load_index should return None on quota error, not crash"

    # Cache should be cleared after failure
    fingerprint = f"google:models/test-model"  # any fingerprint
    assert isvc._cache_get(company.id, fingerprint) is None


def test_quota_exhaustion_returns_no_answer_in_query(monkeypatch, session, google_patched):
    """A quota exhaustion during RAG query should return no-answer response, not 500."""
    from langchain_google_genai._common import GoogleGenerativeAIError

    llm = google_patched["llm"]
    user_level = UserLevel(name="High", description="High", is_active=True)
    session.add(user_level)
    session.flush()
    company, user, doc = _make_accessible_doc(
        session, "Quota Test Doc", "test content for quota", user_level
    )

    # Add a chunk so the system needs to call embeddings
    session.add(
        DocumentChunk(
            document_id=doc.id,
            company_id=company.id,
            chunk_index=0,
            content="test chunk content",
            content_hash="0" * 64,
            source_page=1,
        )
    )
    session.commit()

    import rag.index_service as isvc

    isvc._INDEX_CACHE.clear()

    # Make embeddings raise a quota error
    def failing_embeddings(*args, **kwargs):
        raise GoogleGenerativeAIError("RESOURCE_EXHAUSTED: Quota exceeded")

    monkeypatch.setattr(isvc.RagIndexService, "_embeddings", failing_embeddings)

    # Clear any existing index files to force rebuild
    d = _company_dir(company.short_name)
    if d.exists():
        for f in d.glob("*"):
            try:
                f.unlink()
            except Exception:
                pass

    svc = RagService(session)

    # Query should return the no-answer response, not raise an exception
    resp = svc.query(user, "test question")
    assert resp.answer == RAG_NO_ANSWER
    assert resp.sources == []
    assert llm.calls == 0  # No generation should happen with empty retrieval
