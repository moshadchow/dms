from fastapi import APIRouter, Depends
from sqlmodel import Session

from core.database import get_session
from core.dependencies import CurrentUser, require_permission
from middleware.rbac import PermissionAction
from rag.schemas import RagQueryRequest, RagQueryResponse
from rag.service import RagService

router = APIRouter()


@router.post("/query", response_model=RagQueryResponse)
def ask_rag(request: RagQueryRequest, current_user: CurrentUser, session: Session = Depends(get_session)):
    service = RagService(session)
    return service.query(current_user, request.question)


@router.get("/history", response_model=list[RagQueryResponse])
def history(current_user: CurrentUser, session: Session = Depends(get_session), _=Depends(require_permission(PermissionAction.VIEW))):
    service = RagService(session)
    return service.history(current_user)


@router.delete("/history/{query_id}")
def delete_history(query_id: int, current_user: CurrentUser, session: Session = Depends(get_session), _=Depends(require_permission(PermissionAction.DELETE))):
    service = RagService(session)
    return service.delete_history(current_user, query_id)
