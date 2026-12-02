from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class RagQueryRequest(BaseModel):
    question: str


class RagSource(BaseModel):
    document_id: int
    document_title: str
    file_name: str
    chunk_index: int
    source_page: Optional[int] = None


class RagQueryResponse(BaseModel):
    id: int
    question: str
    answer: str
    sources: List[RagSource]
    created_at: datetime


class RagHistoryItem(BaseModel):
    id: int
    question: str
    answer: str
    sources: List[RagSource]
    created_at: datetime
