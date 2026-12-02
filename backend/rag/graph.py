import json
import logging
import time
from typing import Annotated, Dict, List, Optional, Tuple

from fastapi import HTTPException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from sqlmodel import Session, select

from categories.models import Category
from core.access import get_user_category_ids, get_user_directory_grant_ids
from core.config import settings
from directories.models import Directory
from documents.models import Document, DocumentStatus
from rag.index_service import RagIndexService
from rag.provider import require_google_api_key
from users.models import User

logger = logging.getLogger("dms.rag")

RAG_NO_ANSWER = "I could not find an answer in the documents you can access"


class RAGState(dict):
    """LangGraph state carrying messages plus retrieved sources/context."""

    messages: Annotated[List[BaseMessage], add_messages]
    sources: List[dict]
    context: str
    answer: str


_LLM: Optional[ChatGoogleGenerativeAI] = None


def _get_llm() -> ChatGoogleGenerativeAI:
    """Lazily construct the Gemini chat client so imports/migrations/tests
    never require a live API key.

    A blank/whitespace key raises a safe configuration error here; otherwise
    the configured key is passed straight to Google, which decides validity.
    """
    global _LLM
    if _LLM is None:
        _LLM = ChatGoogleGenerativeAI(
            model=settings.RAG_CHAT_MODEL,
            google_api_key=require_google_api_key(),
            temperature=0,
        )
    return _LLM


def _llm_content_to_str(resp) -> str:
    """Normalize Gemini chat content (string or list of content-block dicts)
    to a plain string safe to store in the `answer` text column."""
    content = getattr(resp, "content", str(resp))
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content)


def _batch_fetch(
    session: Session, model, ids: List[int]
) -> Dict[int, object]:
    if not ids:
        return {}
    rows = session.exec(select(model).where(model.id.in_(ids))).all()
    return {int(r.id): r for r in rows}


def _user_level_map(
    session: Session, doc_ids: List[int]
) -> Dict[int, set]:
    from documents.models import DocumentUserLevelLink

    if not doc_ids:
        return {}
    rows = session.exec(
        select(DocumentUserLevelLink).where(
            DocumentUserLevelLink.document_id.in_(doc_ids)
        )
    ).all()
    out: Dict[int, set] = {}
    for r in rows:
        out.setdefault(int(r.document_id), set()).add(int(r.user_level_id))
    return out


def _directory_grant_covers_fast(
    directory: Directory,
    dir_map: Dict[int, Directory],
    cat_map: Dict[int, Category],
    grant_ids: set,
    user_company_id: int,
) -> bool:
    """Walk a directory's ancestor chain using preloaded maps (no extra SQL)."""
    current: Optional[Directory] = directory
    seen: set = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.id in grant_ids:
            category = cat_map.get(current.category_id)
            if (
                category is not None
                and category.is_active
                and category.company_id == user_company_id
            ):
                return True
            return False
        if current.parent_id is None:
            break
        current = dir_map.get(current.parent_id)
    return False


def _document_accessible(
    doc: Document,
    dir_map: Dict[int, Directory],
    cat_map: Dict[int, Category],
    user: User,
    grant_ids: set,
    category_ids: set,
    user_level_map: Dict[int, set],
) -> bool:
    """Replicate ensure_document_access + ensure_document_user_level_access
    using preloaded maps so a batch of candidates costs O(1) extra SQL."""
    directory = dir_map.get(doc.directory_id)
    if directory is None:
        return False
    category = cat_map.get(directory.category_id)
    if category is None:
        return False
    if category.company_id != user.company_id:
        return False
    if not category.is_active:
        return False
    if user.is_admin():
        return True
    # Category grant (ensure_category_access).
    if category.id in category_ids:
        return True
    # Explicit directory grant / ancestor cover.
    if _directory_grant_covers_fast(
        directory, dir_map, cat_map, grant_ids, user.company_id
    ):
        return True
    return False


def _user_level_ok(
    user: User, doc: Document, user_level_map: Dict[int, set]
) -> bool:
    """Replicate ensure_document_user_level_access using preloaded links."""
    if user.is_admin():
        return True
    levels = user_level_map.get(doc.id, set())
    if not levels:
        return False
    return user.user_level_id in levels


def build_rag_tool(
    session: Session,
    company_id: int,
    company_short_name: str,
    user: User,
):
    """Build the single LangGraph tool: ``rag_tool``.

    It performs bounded over-fetch from the company FAISS index, then
    authorizes candidates with batched parameterized lookups (no N+1), and
    returns source-labelled context for generation.
    """
    index_service = RagIndexService(session)

    @tool
    def rag_tool(question: str) -> str:
        """Retrieve authorized document context for the question."""
        vs = index_service.load_index(company_id, company_short_name)
        if vs is None:
            # No chunks for this company yet: empty retrieval, no 500.
            return json.dumps({"context": "", "sources": []})
        docs = vs.similarity_search(question, k=settings.RAG_RETRIEVAL_FETCH_K)

        # Dedupe candidates by document, keeping the highest-similarity chunk.
        seen: set = set()
        uniq: List[Tuple[int, dict, str]] = []
        for d in docs:
            md = d.metadata or {}
            doc_id = md.get("document_id")
            if doc_id is None:
                continue
            # Chunk metadata carries company_id; never mix tenants.
            if md.get("company_id") != user.company_id:
                continue
            doc_id = int(doc_id)
            if doc_id in seen:
                continue
            seen.add(doc_id)
            page_content = getattr(d, "page_content", "") or ""
            uniq.append((doc_id, md, page_content))

        if not uniq:
            return json.dumps({"context": "", "sources": []})

        doc_ids = [doc_id for doc_id, _, _ in uniq]
        doc_map = _batch_fetch(session, Document, doc_ids)
        dir_ids = [int(r.directory_id) for r in doc_map.values()]
        dir_map = _batch_fetch(session, Directory, dir_ids)
        cat_ids = [int(r.category_id) for r in dir_map.values()]
        cat_map = _batch_fetch(session, Category, cat_ids)
        user_level_map = _user_level_map(session, doc_ids)
        grant_ids = get_user_directory_grant_ids(session, user.id)
        category_ids = get_user_category_ids(session, user.id)

        final: List[Tuple[object, dict, object, object, str]] = []
        sources: List[dict] = []
        for doc_id, md, page_content in uniq:
            doc = doc_map.get(doc_id)
            if doc is None:
                continue
            if doc.status != DocumentStatus.ACTIVE:
                continue
            if not _document_accessible(
                doc, dir_map, cat_map, user, grant_ids, category_ids, user_level_map
            ):
                continue
            if not _user_level_ok(user, doc, user_level_map):
                continue
            directory = dir_map.get(int(doc.directory_id))
            category = cat_map.get(int(directory.category_id)) if directory else None
            final.append((doc, md, directory, category, page_content))
            if doc.id not in {s["document_id"] for s in sources}:
                sources.append(
                    {
                        "document_id": doc.id,
                        "document_title": doc.title,
                        "file_name": doc.file_name,
                        "chunk_index": int(md.get("chunk_index", 0)),
                        "source_page": md.get("source_page"),
                    }
                )
            if len(final) >= settings.RAG_RETRIEVAL_FINAL_K:
                break

        context_parts: List[str] = []
        budget = int(settings.RAG_CONTEXT_MAX_CHARS)
        used = 0
        for doc, md, _directory, _category, page_content in final:
            header = f"[{doc.title}] (page {md.get('source_page')}, chunk {md.get('chunk_index')})"
            piece = f"{header}: {page_content}\n"
            if used + len(piece) > budget and used > 0:
                break
            context_parts.append(piece)
            used += len(piece)

        return json.dumps(
            {"context": "\n".join(context_parts), "sources": sources}
        )

    return rag_tool


def build_graph(
    session: Session,
    company_id: int,
    company_short_name: str,
    user: User,
):
    """Compile the LangGraph.

    ``chat_node`` calls ``rag_tool`` once (deterministic) to retrieve
    authorized context, then feeds that context to Gemini for the final
    generation turn. The generation LLM is intentionally NOT bound to any
    tool: the context is already in the prompt, so binding ``rag_tool`` only
    invites the model to emit a tool-call (empty text) and loop. An empty
    generation is treated as a provider failure (503), never as the
    no-answer fallback — that fallback is reserved for empty retrieval.
    """
    rag_tool = build_rag_tool(session, company_id, company_short_name, user)
    llm = _get_llm()

    def chat_node(state: RAGState, config) -> dict:
        question = (
            state["messages"][-1].content if state.get("messages") else ""
        )
        # Call rag_tool exactly once; its output is supplied to the model.
        start = time.perf_counter()
        result = json.loads(rag_tool.invoke(question))
        retrieval_ms = (time.perf_counter() - start) * 1000
        context = result.get("context", "") or ""
        sources = result.get("sources", []) or []

        if not context:
            # Authorized retrieval produced no usable chunks: this is the only
            # path that yields the no-answer fallback.
            answer = RAG_NO_ANSWER
        else:
            try:
                llm_start = time.perf_counter()
                sys = SystemMessage(
                    content=(
                        "Answer only from the provided context and cite sources. "
                        "If the context does not contain the answer, say so."
                    )
                )
                human = HumanMessage(
                    content=question + "\n\nContext:\n" + context
                )
                resp = llm.invoke([sys, human])
                answer = _llm_content_to_str(resp)
                gen_ms = (time.perf_counter() - llm_start) * 1000
                if not answer.strip():
                    # A successful retrieval but empty generation is a provider
                    # problem, not "no answer found". Log non-sensitive shape
                    # and surface a safe 503 instead of the no-answer fallback.
                    logger.warning(
                        "rag generation empty: context_len=%d resp_type=%s",
                        len(context),
                        type(resp).__name__,
                    )
                    raise HTTPException(
                        status_code=503, detail="RAG provider unavailable"
                    )
            except HTTPException:
                # Configuration errors (e.g. blank key) propagate unchanged.
                raise
            except Exception as exc:
                # Provider/auth failure: safe generic 503, no fabricated result.
                # Log only the exception class and (optional) provider status so
                # the failure can be triaged — never the message, key, payload,
                # or stack trace.
                logger.warning(
                    "rag generation failed: %s status=%s",
                    type(exc).__name__,
                    getattr(exc, "status_code", None),
                )
                raise HTTPException(
                    status_code=503, detail="RAG provider unavailable"
                )
            logger.info(
                "rag phases retrieval_ms=%.1f generation_ms=%.1f",
                retrieval_ms,
                gen_ms,
            )
            return {
                "messages": [AIMessage(content=answer)],
                "answer": answer,
                "sources": sources,
                "context": context,
            }

        logger.info("rag phases retrieval_ms=%.1f generation_ms=0.0", retrieval_ms)
        return {
            "messages": [AIMessage(content=answer)],
            "answer": answer,
            "sources": sources,
            "context": context,
        }

    graph = StateGraph(RAGState)
    graph.add_node("chat", chat_node)
    graph.add_node("tools", ToolNode([rag_tool]))
    graph.add_edge(START, "chat")
    graph.add_conditional_edges("chat", tools_condition)
    graph.add_edge("tools", "chat")
    return graph.compile()
