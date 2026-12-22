import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import EmailStr
from sqlalchemy import JSON, Column, DateTime, Text
from sqlmodel import Field, Relationship, SQLModel


def get_datetime_utc() -> datetime:
    return datetime.now(UTC)


# Shared properties
class UserBase(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = True
    is_superuser: bool = False
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on creation
class UserCreate(UserBase):
    password: str = Field(min_length=8, max_length=128)


class UserRegister(SQLModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on update, all are optional
class UserUpdate(SQLModel):
    email: EmailStr | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    is_superuser: bool | None = None
    full_name: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserUpdateMe(SQLModel):
    full_name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = Field(default=None, max_length=255)


class UpdatePassword(SQLModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


# Database model, database table inferred from class name
class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str
    created_at: datetime | None = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),  # type: ignore
    )
    items: list[Item] = Relationship(back_populates="owner", cascade_delete=True)


# Properties to return via API, id is always required
class UserPublic(UserBase):
    id: uuid.UUID
    created_at: datetime | None = None


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


# Shared properties
class ItemBase(SQLModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)


# Properties to receive on item creation
class ItemCreate(ItemBase):
    pass


# Properties to receive on item update
class ItemUpdate(SQLModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)


# Database model, database table inferred from class name
class Item(ItemBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime | None = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),  # type: ignore
    )
    owner_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    owner: User | None = Relationship(back_populates="items")


# Properties to return via API, id is always required
class ItemPublic(ItemBase):
    id: uuid.UUID
    owner_id: uuid.UUID
    created_at: datetime | None = None


class ItemsPublic(SQLModel):
    data: list[ItemPublic]
    count: int


# Generic message
class Message(SQLModel):
    message: str


# JSON payload containing access token
class Token(SQLModel):
    access_token: str
    token_type: str = "bearer"


# Contents of JWT token
class TokenPayload(SQLModel):
    sub: str | None = None


class NewPassword(SQLModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)


class AIConversationBase(SQLModel):
    title: str = Field(default="New conversation", max_length=255)
    status: str = Field(default="active", max_length=32)


class AIConversation(AIConversationBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class AIConversationPublic(AIConversationBase):
    id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class AIMessageBase(SQLModel):
    role: str = Field(max_length=32)
    content: str
    sources: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    token_usage: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))


class AIMessage(AIMessageBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    conversation_id: uuid.UUID = Field(
        foreign_key="aiconversation.id", nullable=False, ondelete="CASCADE"
    )
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    sources: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    token_usage: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class AIMessagePublic(AIMessageBase):
    id: uuid.UUID
    conversation_id: uuid.UUID
    user_id: uuid.UUID
    created_at: datetime


class APIDocumentBase(SQLModel):
    title: str = Field(max_length=255)
    source_type: str = Field(default="text", max_length=32)
    content_type: str = Field(default="text/plain", max_length=255)
    document_metadata: dict[str, Any] = Field(default_factory=dict, sa_column=Column("metadata", JSON))
    status: str = Field(default="pending", max_length=32)


class APIDocument(APIDocumentBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    file_name: str | None = Field(default=None, max_length=255)
    content_hash: str = Field(max_length=64)
    document_metadata: dict[str, Any] = Field(default_factory=dict, sa_column=Column("metadata", JSON))
    content: str = Field(default="", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class APIDocumentPublic(APIDocumentBase):
    id: uuid.UUID
    user_id: uuid.UUID
    file_name: str | None
    content_hash: str
    created_at: datetime
    updated_at: datetime


class APIDocumentChunk(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    document_id: uuid.UUID = Field(
        foreign_key="apidocument.id", nullable=False, ondelete="CASCADE"
    )
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    chunk_index: int
    content: str = Field(sa_column=Column(Text, nullable=False))
    embedding: list[float] = Field(default_factory=list, sa_column=Column(JSON))
    chunk_metadata: dict[str, Any] = Field(default_factory=dict, sa_column=Column("metadata", JSON))
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class GeneratedTestCaseBase(SQLModel):
    name: str = Field(max_length=255)
    description: str
    method: str = Field(max_length=16)
    endpoint: str
    headers: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    request_body: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    expected_status: int = 200
    expected_schema: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    assertions: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    category: str = Field(default="positive", max_length=32)
    status: str = Field(default="generated", max_length=32)


class GeneratedTestCase(GeneratedTestCaseBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    document_id: uuid.UUID | None = Field(default=None, foreign_key="apidocument.id")
    approved: bool = False
    headers: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    request_body: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    expected_schema: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    assertions: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class GeneratedTestCasePublic(GeneratedTestCaseBase):
    id: uuid.UUID
    user_id: uuid.UUID
    document_id: uuid.UUID | None
    approved: bool
    created_at: datetime


class AgentWorkflow(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    requirement: str = Field(sa_column=Column(Text, nullable=False))
    state: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    status: str = Field(default="planning", max_length=32)
    checkpoint: int = 0
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class TestExecutionResult(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    test_case_id: uuid.UUID = Field(
        foreign_key="generatedtestcase.id", nullable=False, ondelete="CASCADE"
    )
    workflow_id: uuid.UUID | None = Field(default=None, foreign_key="agentworkflow.id")
    passed: bool
    status_code: int | None = None
    response_body: dict[str, Any] | list[Any] = Field(default_factory=dict, sa_column=Column(JSON))
    response_headers: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    validation: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    error: str | None = None
    response_time_ms: float = 0
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class TestingReport(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    workflow_id: uuid.UUID | None = Field(default=None, foreign_key="agentworkflow.id")
    title: str = Field(default="API Testing Report", max_length=255)
    summary: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    results: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    recommendations: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))


class AIUsageLog(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    provider: str = Field(max_length=64)
    model: str = Field(max_length=128)
    operation: str = Field(max_length=64)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0
    success: bool = True
    error: str | None = None
    created_at: datetime = Field(default_factory=get_datetime_utc, sa_type=DateTime(timezone=True))
