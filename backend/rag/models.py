from datetime import datetime
from typing import List, Optional
from sqlmodel import SQLModel, Field
from sqlalchemy import Column, JSON


class RagQuery(SQLModel, table=True):
    __tablename__ = "rag_queries"
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    question: str
    answer: str
    sources: List[dict] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=datetime.utcnow, index=True)


class DocumentChunk(SQLModel, table=True):
    __tablename__ = "document_chunks"
    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key="documents.id", index=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    chunk_index: int
    content: str
    content_hash: str = Field(max_length=64)
    source_page: Optional[int] = None
    indexed_at: datetime = Field(default_factory=datetime.utcnow)
