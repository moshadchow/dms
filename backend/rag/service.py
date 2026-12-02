import hashlib
import logging
import time

from fastapi import HTTPException
from sqlmodel import Session, select

from core.config import settings
from documents.models import DocumentStatus
from documents.utils import resolve_storage_path
from pypdf import PdfReader
from langchain_core.messages import HumanMessage
from langchain_text_splitters import RecursiveCharacterTextSplitter

from rag.graph import build_graph, RAG_NO_ANSWER
from rag.index_service import RagIndexService
from rag.models import RagQuery, DocumentChunk
from rag.schemas import RagQueryResponse, RagSource
from users.models import User
from company_profile.models import Company
from audit.models import AuditAction, AuditModule
from audit.service import AuditService

logger = logging.getLogger("dms.rag")


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RagService:
    def __init__(self, session: Session):
        self.session = session
        self.index_service = RagIndexService(session)

    def _company(self, user: User) -> Company:
        company = self.session.get(Company, user.company_id)
        if not company:
            raise HTTPException(status_code=404, detail="Company not found")
        return company

    def query(self, user: User, question: str) -> RagQueryResponse:
        t_total = time.perf_counter()

        question = question.strip()
        if not question:
            raise HTTPException(status_code=422, detail="Question is required")
        if len(question) > 4000:
            raise HTTPException(status_code=422, detail="Question too long")

        company = self._company(user)
        if any(getattr(r, "name", None) == "SUPERADMIN" for r in (getattr(user, "roles", []) or [])):
            raise HTTPException(status_code=403, detail="No company scope")

        # Retrieval + generation run through the compiled LangGraph (single
        # rag_tool). The graph enforces company scoping, authorization, and
        # the no-answer / provider-failure behavior.
        t_graph = time.perf_counter()
        graph = build_graph(self.session, company.id, company.short_name, user)
        result = graph.invoke(
            {
                "messages": [HumanMessage(content=question)],
                "sources": [],
                "context": "",
                "answer": "",
            }
        )
        t_graph_ms = (time.perf_counter() - t_graph) * 1000

        # The answer rides in the final AIMessage content; fall back to the
        # state key for safety.
        answer = ""
        messages = result.get("messages") or []
        if messages:
            last = messages[-1]
            answer = getattr(last, "content", "") or ""
        if not answer:
            answer = result.get("answer") or RAG_NO_ANSWER
        sources = result.get("sources", []) or []

        # Persist history + audit.
        t_persist = time.perf_counter()
        sources_list = [dict(s) for s in (sources or [])]
        rq = RagQuery(
            company_id=user.company_id,
            user_id=user.id,
            question=question,
            answer=answer,
            sources=sources_list,
        )
        self.session.add(rq)
        self.session.commit()
        self.session.refresh(rq)

        AuditService(self.session).log_event(
            action=AuditAction.VIEW_DOCUMENT,
            module=AuditModule.DOCUMENTS,
            company_id=user.company_id,
            user=user,
            entity_id=str(rq.id),
            new_value={"sources": len(sources_list)},
        )
        t_persist_ms = (time.perf_counter() - t_persist) * 1000
        t_total_ms = (time.perf_counter() - t_total) * 1000

        logger.info(
            "rag query total_ms=%.1f graph_ms=%.1f persist_ms=%.1f sources=%d",
            t_total_ms,
            t_graph_ms,
            t_persist_ms,
            len(sources_list),
        )

        return RagQueryResponse(
            id=rq.id,
            question=rq.question,
            answer=rq.answer,
            sources=[RagSource(**s) for s in rq.sources],
            created_at=rq.created_at,
        )

    def history(self, user: User):
        rows = self.session.exec(
            select(RagQuery)
            .where(RagQuery.user_id == user.id, RagQuery.company_id == user.company_id)
            .order_by(RagQuery.created_at.desc())
        ).all()
        return [
            RagQueryResponse(
                id=r.id,
                question=r.question,
                answer=r.answer,
                sources=[RagSource(**s) for s in (r.sources or [])],
                created_at=r.created_at,
            )
            for r in rows
        ]

    def delete_history(self, user: User, query_id: int):
        rq = self.session.get(RagQuery, query_id)
        if not rq or rq.user_id != user.id or rq.company_id != user.company_id:
            raise HTTPException(status_code=404, detail="Not found")
        self.session.delete(rq)
        self.session.commit()
        AuditService(self.session).log_event(
            action=AuditAction.DELETE_DOCUMENT,
            module=AuditModule.DOCUMENTS,
            company_id=user.company_id,
            user=user,
            entity_id=str(query_id),
        )
        return {"status": "deleted"}

    def index_document(self, document, company):

        if getattr(document, "status", None) != DocumentStatus.ACTIVE:
            self.remove_document(document, company)
            return
        # AV scan check
        av = getattr(document, "av_scan", None)
        if av is not None and getattr(av, "scan_status", None) not in (None, "CLEAN", "clean"):
            self.remove_document(document, company)
            return

        if not str(document.file_name).lower().endswith(".pdf"):
            return

        path = resolve_storage_path(document.storage_path, company)
        if not path.exists():
            return

        # remove old chunks
        self.session.exec(__import__("sqlmodel").select(DocumentChunk).where(DocumentChunk.document_id == document.id)).all()
        # delete existing
        from sqlmodel import select
        existing = self.session.exec(select(DocumentChunk).where(DocumentChunk.document_id == document.id)).all()
        for c in existing:
            self.session.delete(c)
        self.session.commit()

        # extract
        try:
            reader = PdfReader(str(path))
        except Exception as exc:
            import logging
            logging.getLogger("dms.rag").exception("PDF read failed: %s", exc)
            return
        splitter = RecursiveCharacterTextSplitter(chunk_size=settings.RAG_CHUNK_SIZE, chunk_overlap=settings.RAG_CHUNK_OVERLAP)
        chunks_to_add = []
        idx = 0
        for page_no, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            if not text.strip():
                continue
            if len(text) > settings.RAG_MAX_EXTRACTION_CHARS:
                text = text[:settings.RAG_MAX_EXTRACTION_CHARS]
            for chunk in splitter.split_text(text):
                if not chunk.strip():
                    continue
                if idx >= settings.RAG_MAX_CHUNKS_PER_DOC:
                    break
                dc = DocumentChunk(
                    document_id=document.id,
                    company_id=company.id,
                    chunk_index=idx,
                    content=chunk,
                    content_hash=_content_hash(chunk),
                    source_page=page_no,
                )
                self.session.add(dc)
                chunks_to_add.append(dc)
                idx += 1
            if idx >= settings.RAG_MAX_CHUNKS_PER_DOC:
                break
        self.session.commit()
        self.index_service.rebuild_company_index(company.id, company.short_name)

    def remove_document(self, document, company):
        from sqlmodel import select
        existing = self.session.exec(select(DocumentChunk).where(DocumentChunk.document_id == document.id)).all()
        for c in existing:
            self.session.delete(c)
        self.session.commit()
        self.index_service.rebuild_company_index(company.id, company.short_name)
