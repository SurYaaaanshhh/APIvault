import hashlib
import io
import ipaddress
import json
import socket
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy import text
from sqlmodel import col, select

from app.agents import build_test_agent_graph
from app.ai import (
    LLMProvider,
    chunk_text,
    cosine_similarity,
    parse_document,
    sanitize_prompt,
    validate_response_status,
)
from app.api.deps import CurrentUser, SessionDep
from app.core.config import settings
from app.models import (
    AgentWorkflow,
    AIConversation,
    AIConversationPublic,
    AIMessage,
    AIMessagePublic,
    AIUsageLog,
    APIDocument,
    APIDocumentChunk,
    APIDocumentPublic,
    GeneratedTestCase,
    GeneratedTestCasePublic,
    TestExecutionResult,
    TestingReport,
)

router = APIRouter(prefix="/ai", tags=["ai"])
llm = LLMProvider()


def _sync_pgvector_embedding(
    session: SessionDep,
    chunk_id: uuid.UUID,
    embedding: list[float],
) -> None:
    if getattr(getattr(session.bind, "dialect", None), "name", "") != "postgresql":
        return
    session.exec(
        text(
            "UPDATE apidocumentchunk "
            "SET embedding_vector = CAST(:embedding AS vector) "
            "WHERE id = :chunk_id"
        ),
        params={
            "chunk_id": str(chunk_id),
            "embedding": f"[{','.join(str(value) for value in embedding)}]",
        },
    )


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    conversation_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] = Field(default_factory=list)


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    message: AIMessagePublic
    sources: list[dict[str, Any]] = Field(default_factory=list)


class TestGenerationRequest(BaseModel):
    requirement: str = Field(min_length=1, max_length=10000)
    endpoint: str = "/api/v1/items"
    document_id: uuid.UUID | None = None


class TestApprovalRequest(BaseModel):
    approved: bool


class TestExecutionRequest(BaseModel):
    base_url: str = Field(default="http://localhost:8000")
    workflow_id: uuid.UUID | None = None


class MCPToolRequest(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class OpenAPIImportRequest(BaseModel):
    openapi: dict[str, Any] = Field(min_length=1)


def _get_owned_conversation(session: SessionDep, current_user: CurrentUser, conversation_id: uuid.UUID) -> AIConversation:
    conversation = session.get(AIConversation, conversation_id)
    if not conversation or conversation.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


@router.post("/conversations", response_model=AIConversationPublic)
def create_conversation(session: SessionDep, current_user: CurrentUser) -> AIConversation:
    conversation = AIConversation(user_id=current_user.id)
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return conversation


@router.get("/conversations", response_model=list[AIConversationPublic])
def list_conversations(session: SessionDep, current_user: CurrentUser) -> list[AIConversation]:
    statement = (
        select(AIConversation)
        .where(AIConversation.user_id == current_user.id)
        .order_by(col(AIConversation.updated_at).desc())
    )
    return list(session.exec(statement).all())


@router.get("/conversations/{conversation_id}/messages", response_model=list[AIMessagePublic])
def list_messages(
    session: SessionDep,
    current_user: CurrentUser,
    conversation_id: uuid.UUID,
) -> list[AIMessage]:
    _get_owned_conversation(session, current_user, conversation_id)
    statement = (
        select(AIMessage)
        .where(AIMessage.conversation_id == conversation_id)
        .where(AIMessage.user_id == current_user.id)
        .order_by(col(AIMessage.created_at).asc())
    )
    return list(session.exec(statement).all())


async def _retrieve_context(
    session: SessionDep,
    current_user: CurrentUser,
    query: str,
    document_ids: list[uuid.UUID],
) -> tuple[str, list[dict[str, Any]]]:
    query_embedding = await llm.embed(query)
    if getattr(getattr(session.bind, "dialect", None), "name", "") == "postgresql":
        document_filter = ""
        params: dict[str, Any] = {
            "user_id": str(current_user.id),
            "query": f"[{','.join(str(value) for value in query_embedding)}]",
        }
        if document_ids:
            document_filter = "AND document_id = ANY(CAST(:document_ids AS uuid[]))"
            params["document_ids"] = [str(document_id) for document_id in document_ids]
        rows = session.exec(
            text(
                "SELECT id, document_id, chunk_index, content, "
                "(embedding_vector <=> CAST(:query AS vector)) AS distance "
                "FROM apidocumentchunk "
                "WHERE user_id = CAST(:user_id AS uuid) "
                f"{document_filter} "
                "ORDER BY embedding_vector <=> CAST(:query AS vector) "
                "LIMIT 5"
            ),
            params=params,
        ).all()
        context_parts: list[str] = []
        sources: list[dict[str, Any]] = []
        for row in rows:
            document = session.get(APIDocument, uuid.UUID(str(row.document_id)))
            source = {
                "document_id": str(row.document_id),
                "title": document.title if document else "API documentation",
                "chunk_index": int(row.chunk_index),
                "score": round(max(0.0, 1.0 - float(row.distance)), 4),
            }
            sources.append(source)
            context_parts.append(f"[Source: {source['title']}]\n{row.content}")
        return "\n\n".join(context_parts), sources

    statement = select(APIDocumentChunk).where(APIDocumentChunk.user_id == current_user.id)
    if document_ids:
        statement = statement.where(col(APIDocumentChunk.document_id).in_(document_ids))
    chunks = list(session.exec(statement).all())
    ranked = [
        (cosine_similarity(query_embedding, chunk.embedding), chunk)
        for chunk in chunks
    ]
    ranked.sort(key=lambda item: item[0], reverse=True)
    top = ranked[:5]
    context_parts: list[str] = []
    sources: list[dict[str, Any]] = []
    for score, chunk in top:
        if score <= 0:
            continue
        document = session.get(APIDocument, chunk.document_id)
        source = {
            "document_id": str(chunk.document_id),
            "title": document.title if document else "API documentation",
            "chunk_index": chunk.chunk_index,
            "score": round(score, 4),
        }
        sources.append(source)
        context_parts.append(f"[Source: {source['title']}]\n{chunk.content}")
    return "\n\n".join(context_parts), sources


@router.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest, session: SessionDep, current_user: CurrentUser) -> ChatResponse:
    try:
        request.message = sanitize_prompt(request.message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if request.conversation_id:
        conversation = _get_owned_conversation(session, current_user, request.conversation_id)
    else:
        conversation = AIConversation(user_id=current_user.id, title=request.message[:80])
        session.add(conversation)
        session.commit()
        session.refresh(conversation)

    history_statement = (
        select(AIMessage)
        .where(AIMessage.conversation_id == conversation.id)
        .where(AIMessage.user_id == current_user.id)
        .order_by(col(AIMessage.created_at).asc())
        .limit(20)
    )
    history = list(session.exec(history_statement).all())
    context, sources = await _retrieve_context(session, current_user, request.message, request.document_ids)

    system_prompt = (
        "You are APIvault AI, an authorized API testing assistant. "
        "Use only the supplied documentation context for API-specific claims. "
        "Do not invent credentials or suggest executing unauthorized requests. "
        "Include source references when relevant."
    )
    if context:
        system_prompt += f"\n\nRelevant documentation:\n{context}"
    messages = [{"role": "system", "content": system_prompt}]
    messages.extend({"role": message.role, "content": message.content} for message in history)
    messages.append({"role": "user", "content": request.message})

    started = datetime.now(UTC)
    tool_definitions = [
        {
            "type": "function",
            "function": {
                "name": "search_api_documentation",
                "description": "Search the user's authorized API documentation.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_api_collections",
                "description": "List API collections owned by or authorized for the current user.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]

    async def tool_executor(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "search_api_documentation":
            tool_context, tool_sources = await _retrieve_context(
                session,
                current_user,
                str(arguments.get("query", request.message)),
                request.document_ids,
            )
            return {"context": tool_context, "sources": tool_sources}
        if name == "list_api_collections":
            from app.models import Item

            statement = select(Item).where(Item.owner_id == current_user.id)
            if current_user.is_superuser:
                statement = select(Item)
            return {
                "collections": [
                    item.model_dump()
                    for item in session.exec(statement).all()
                ]
            }
        return {"error": "Unknown or unauthorized tool"}

    result = await llm.complete_with_tools(
        messages,
        tool_definitions,
        tool_executor,
    )
    latency_ms = (datetime.now(UTC) - started).total_seconds() * 1000

    user_message = AIMessage(
        conversation_id=conversation.id,
        user_id=current_user.id,
        role="user",
        content=request.message,
    )
    assistant_message = AIMessage(
        conversation_id=conversation.id,
        user_id=current_user.id,
        role="assistant",
        content=result.content,
        sources=sources,
        token_usage={
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
        },
    )
    conversation.updated_at = datetime.now(UTC)
    session.add(conversation)
    session.add(user_message)
    session.add(assistant_message)
    usage = AIUsageLog(
        user_id=current_user.id,
        provider=settings.LLM_PROVIDER,
        model=settings.LLM_MODEL,
        operation="chat",
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        latency_ms=latency_ms,
    )
    session.add(usage)
    session.commit()
    session.refresh(assistant_message)
    return ChatResponse(
        conversation_id=conversation.id,
        message=AIMessagePublic.model_validate(assistant_message),
        sources=sources,
    )


@router.post("/chat/stream")
async def chat_stream(request: ChatRequest, session: SessionDep, current_user: CurrentUser) -> StreamingResponse:
    try:
        request.message = sanitize_prompt(request.message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    context, sources = await _retrieve_context(session, current_user, request.message, request.document_ids)
    prompt = request.message
    if context:
        prompt = f"Documentation context:\n{context}\n\nQuestion:\n{request.message}"

    async def event_stream():
        async for chunk in llm.stream([{"role": "system", "content": "You are APIvault AI."}, {"role": "user", "content": prompt}]):
            yield f"data: {json.dumps({'delta': chunk, 'sources': sources})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/documents", response_model=APIDocumentPublic)
async def upload_document(
    session: SessionDep,
    current_user: CurrentUser,
    file: UploadFile = File(...),
    title: str | None = None,
) -> APIDocument:
    content = await file.read()
    max_bytes = settings.AI_MAX_FILE_SIZE_MB * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail="Uploaded document exceeds the configured size limit")
    try:
        parsed = parse_document(content, file.filename or "document.txt", file.content_type or "text/plain")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not parsed.strip():
        raise HTTPException(status_code=400, detail="Uploaded document contains no readable text")

    content_hash = hashlib.sha256(content).hexdigest()
    existing = session.exec(
        select(APIDocument)
        .where(APIDocument.user_id == current_user.id)
        .where(APIDocument.content_hash == content_hash)
    ).first()
    if existing:
        existing.status = "indexed"
        existing.updated_at = datetime.now(UTC)
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing

    document = APIDocument(
        user_id=current_user.id,
        title=title or file.filename or "API documentation",
        source_type=(file.filename or "").rsplit(".", 1)[-1].lower() or "text",
        content_type=file.content_type or "text/plain",
        file_name=file.filename,
        content_hash=content_hash,
        document_metadata={"file_name": file.filename, "content_type": file.content_type},
        content=parsed,
        status="indexing",
    )
    session.add(document)
    session.commit()
    session.refresh(document)

    for index, chunk in enumerate(chunk_text(parsed)):
        embedding = await llm.embed(chunk)
        chunk_row = APIDocumentChunk(
            document_id=document.id,
            user_id=current_user.id,
            chunk_index=index,
            content=chunk,
            embedding=embedding,
            chunk_metadata={"file_name": file.filename, "source_type": document.source_type},
        )
        session.add(chunk_row)
        session.commit()
        session.refresh(chunk_row)
        _sync_pgvector_embedding(session, chunk_row.id, embedding)
    document.status = "indexed"
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


@router.get("/documents", response_model=list[APIDocumentPublic])
def list_documents(session: SessionDep, current_user: CurrentUser) -> list[APIDocument]:
    statement = (
        select(APIDocument)
        .where(APIDocument.user_id == current_user.id)
        .order_by(col(APIDocument.updated_at).desc())
    )
    return list(session.exec(statement).all())


@router.post("/documents/import-openapi", response_model=APIDocumentPublic)
async def import_openapi(
    request: OpenAPIImportRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> APIDocument:
    document_object = request.openapi
    if "openapi" not in document_object and "swagger" not in document_object:
        raise HTTPException(status_code=400, detail="Invalid Swagger/OpenAPI document")
    title = str(document_object.get("info", {}).get("title", "Imported API"))
    paths = document_object.get("paths", {})
    if not isinstance(paths, dict):
        raise HTTPException(status_code=400, detail="OpenAPI paths must be an object")
    lines = [f"{title} API documentation", ""]
    for path, methods in paths.items():
        if not isinstance(methods, dict):
            continue
        for method, operation in methods.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            summary = operation.get("summary", "") if isinstance(operation, dict) else ""
            description = operation.get("description", "") if isinstance(operation, dict) else ""
            lines.append(f"{method.upper()} {path}")
            if summary:
                lines.append(str(summary))
            if description:
                lines.append(str(description))
    parsed = "\n".join(lines)
    raw = json.dumps(document_object, ensure_ascii=False).encode("utf-8")
    content_hash = hashlib.sha256(raw).hexdigest()
    existing = session.exec(
        select(APIDocument)
        .where(APIDocument.user_id == current_user.id)
        .where(APIDocument.content_hash == content_hash)
    ).first()
    if existing:
        existing.status = "indexed"
        existing.updated_at = datetime.now(UTC)
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing
    document = APIDocument(
        user_id=current_user.id,
        title=title,
        source_type="openapi",
        content_type="application/json",
        file_name="openapi.json",
        content_hash=content_hash,
        content=parsed,
        document_metadata={"imported_paths": len(paths), "format": "OpenAPI"},
        status="indexing",
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    for index, chunk in enumerate(chunk_text(parsed)):
        embedding = await llm.embed(chunk)
        chunk_row = APIDocumentChunk(
            document_id=document.id,
            user_id=current_user.id,
            chunk_index=index,
            content=chunk,
            embedding=embedding,
            chunk_metadata={"source_type": "openapi", "title": title},
        )
        session.add(chunk_row)
        session.commit()
        session.refresh(chunk_row)
        _sync_pgvector_embedding(session, chunk_row.id, embedding)
    document.status = "indexed"
    document.updated_at = datetime.now(UTC)
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


@router.post("/documents/search")
async def search_documents(
    query: str,
    session: SessionDep,
    current_user: CurrentUser,
) -> dict[str, Any]:
    context, sources = await _retrieve_context(session, current_user, query, [])
    return {"query": query, "context": context, "sources": sources}


@router.delete("/documents/{document_id}")
def delete_document(session: SessionDep, current_user: CurrentUser, document_id: uuid.UUID) -> dict[str, str]:
    document = session.get(APIDocument, document_id)
    if not document or document.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Document not found")
    for chunk in session.exec(
        select(APIDocumentChunk).where(APIDocumentChunk.document_id == document_id)
    ).all():
        session.delete(chunk)
    session.delete(document)
    session.commit()
    return {"message": "Document deleted"}


@router.post("/documents/{document_id}/reindex")
async def reindex_document(
    document_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentUser,
) -> APIDocument:
    document = session.get(APIDocument, document_id)
    if not document or document.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Document not found")
    for chunk in session.exec(
        select(APIDocumentChunk).where(APIDocumentChunk.document_id == document_id)
    ).all():
        session.delete(chunk)
    session.commit()
    if not document.file_name:
        raise HTTPException(status_code=409, detail="Document content is unavailable for re-indexing")
    document.status = "indexing"
    session.add(document)
    session.commit()
    session.refresh(document)
    if not document.content.strip():
        raise HTTPException(status_code=409, detail="Document content is unavailable for re-indexing")
    for index, chunk in enumerate(chunk_text(document.content)):
        embedding = await llm.embed(chunk)
        chunk_row = APIDocumentChunk(
            document_id=document.id,
            user_id=current_user.id,
            chunk_index=index,
            content=chunk,
            embedding=embedding,
            chunk_metadata={
                "file_name": document.file_name,
                "source_type": document.source_type,
            },
        )
        session.add(chunk_row)
        session.commit()
        session.refresh(chunk_row)
        _sync_pgvector_embedding(session, chunk_row.id, embedding)
    document.status = "indexed"
    document.updated_at = datetime.now(UTC)
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


@router.post("/test-cases/generate", response_model=list[GeneratedTestCasePublic])
async def generate_test_cases(
    request: TestGenerationRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> list[GeneratedTestCase]:
    try:
        request.requirement = sanitize_prompt(request.requirement)
        request.endpoint = sanitize_prompt(request.endpoint)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if request.document_id:
        document = session.get(APIDocument, request.document_id)
        if not document or document.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Document not found")
    context, _sources = await _retrieve_context(
        session,
        current_user,
        f"{request.requirement} {request.endpoint}",
        [request.document_id] if request.document_id else [],
    )
    plan = await llm.generate_test_plan(request.requirement, request.endpoint, context)
    cases = [case.model_dump() for case in plan.test_cases]
    generated: list[GeneratedTestCase] = []
    for case in cases:
        item = GeneratedTestCase(
            user_id=current_user.id,
            document_id=request.document_id,
            name=case["name"],
            description=case["description"],
            method=case["method"],
            endpoint=case["endpoint"],
            headers=case["headers"],
            request_body=case["request_body"],
            expected_status=case["expected_status"],
            expected_schema=case["expected_schema"],
            assertions=case["assertions"],
            category=case["category"],
        )
        session.add(item)
        generated.append(item)
    session.commit()
    for item in generated:
        session.refresh(item)
    return generated


@router.get("/test-cases", response_model=list[GeneratedTestCasePublic])
def list_test_cases(session: SessionDep, current_user: CurrentUser) -> list[GeneratedTestCase]:
    statement = (
        select(GeneratedTestCase)
        .where(GeneratedTestCase.user_id == current_user.id)
        .order_by(col(GeneratedTestCase.created_at).desc())
    )
    return list(session.exec(statement).all())


@router.post("/test-cases/{test_case_id}/approve", response_model=GeneratedTestCasePublic)
def approve_test_case(
    test_case_id: uuid.UUID,
    request: TestApprovalRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> GeneratedTestCase:
    test_case = session.get(GeneratedTestCase, test_case_id)
    if not test_case or test_case.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Test case not found")
    test_case.approved = request.approved
    test_case.status = "approved" if request.approved else "generated"
    session.add(test_case)
    session.commit()
    session.refresh(test_case)
    return test_case


def _is_authorized_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    hostname = parsed.hostname.lower()
    allowed = settings.AI_ALLOWED_HOSTS
    if isinstance(allowed, str):
        try:
            parsed_allowed = json.loads(allowed)
            allowed = parsed_allowed if isinstance(parsed_allowed, list) else []
        except json.JSONDecodeError:
            allowed = [value.strip() for value in allowed.split(",") if value.strip()]
    if allowed:
        return hostname in {value.lower() for value in allowed}
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        address = ipaddress.ip_address(hostname)
        addresses = [address]
    except ValueError:
        try:
            addresses = [
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(hostname, None)
            ]
        except socket.gaierror:
            return False
    return bool(addresses) and all(
        not (
            item.is_private
            or item.is_loopback
            or item.is_link_local
            or item.is_reserved
            or item.is_multicast
        )
        for item in addresses
    )


@router.post("/test-cases/{test_case_id}/execute")
async def execute_test_case(
    test_case_id: uuid.UUID,
    request: TestExecutionRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> TestExecutionResult:
    test_case = session.get(GeneratedTestCase, test_case_id)
    if not test_case or test_case.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Test case not found")
    if settings.AI_REQUIRE_APPROVAL_FOR_EXECUTION and not test_case.approved:
        raise HTTPException(status_code=409, detail="Test case requires explicit human approval")
    url = f"{request.base_url.rstrip('/')}{test_case.endpoint}"
    if not _is_authorized_url(url):
        raise HTTPException(status_code=403, detail="Target endpoint is not in the authorized allowlist")

    started = datetime.now(UTC)
    status_code: int | None = None
    response_body: dict[str, Any] = {}
    response_headers: dict[str, Any] = {}
    error: str | None = None
    try:
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
            response = await client.request(
                test_case.method,
                url,
                headers=test_case.headers,
                json=test_case.request_body if test_case.request_body else None,
            )
        status_code = response.status_code
        response_headers = dict(response.headers)
        try:
            response_body = response.json()
        except json.JSONDecodeError:
            response_body = {"text": response.text}
    except httpx.HTTPError as exc:
        error = str(exc)
    elapsed = (datetime.now(UTC) - started).total_seconds() * 1000
    validation = validate_response_status(status_code or 0, test_case.expected_status)
    passed = bool(validation["passed"]) and error is None
    result = TestExecutionResult(
        user_id=current_user.id,
        test_case_id=test_case.id,
        workflow_id=request.workflow_id,
        passed=passed,
        status_code=status_code,
        response_body=response_body,
        response_headers=response_headers,
        validation=validation,
        error=error,
        response_time_ms=elapsed,
    )
    session.add(result)
    test_case.status = "executed"
    session.add(test_case)
    session.commit()
    session.refresh(result)
    return result


@router.post("/workflows")
async def start_workflow(
    requirement: str,
    session: SessionDep,
    current_user: CurrentUser,
) -> AgentWorkflow:
    workflow = AgentWorkflow(
        user_id=current_user.id,
        requirement=requirement,
        checkpoint=1,
        status="awaiting_approval",
        state={
            "requirement": requirement,
            "plan": ["planner", "documentation", "test_generation"],
            "approved": False,
        },
    )
    session.add(workflow)
    session.commit()
    session.refresh(workflow)
    graph = build_test_agent_graph()
    state = await graph.ainvoke(
        {
            "requirement": requirement,
            "endpoint": "/api/v1/items",
            "context": "",
            "approved": False,
        },
        config={"configurable": {"thread_id": str(workflow.id)}},
    )
    workflow.checkpoint = int(state.get("checkpoint", 1))
    workflow.state = dict(state)
    session.add(workflow)
    session.commit()
    session.refresh(workflow)
    return workflow


@router.get("/reports")
def list_reports(session: SessionDep, current_user: CurrentUser) -> list[TestingReport]:
    statement = (
        select(TestingReport)
        .where(TestingReport.user_id == current_user.id)
        .order_by(col(TestingReport.created_at).desc())
    )
    return list(session.exec(statement).all())


@router.get("/executions", response_model=list[TestExecutionResult])
def list_executions(session: SessionDep, current_user: CurrentUser) -> list[TestExecutionResult]:
    statement = (
        select(TestExecutionResult)
        .where(TestExecutionResult.user_id == current_user.id)
        .order_by(col(TestExecutionResult.created_at).desc())
    )
    return list(session.exec(statement).all())


@router.post("/reports/generate", response_model=TestingReport)
async def generate_report(
    workflow_id: uuid.UUID | None,
    session: SessionDep,
    current_user: CurrentUser,
) -> TestingReport:
    statement = select(TestExecutionResult).where(TestExecutionResult.user_id == current_user.id)
    if workflow_id:
        statement = statement.where(TestExecutionResult.workflow_id == workflow_id)
    results = list(session.exec(statement).all())
    total = len(results)
    passed = sum(1 for result in results if result.passed)
    failed = total - passed
    response_times = [result.response_time_ms for result in results if result.response_time_ms >= 0]
    summary = {
        "total": total,
        "passed": passed,
        "failed": failed,
        "success_percentage": round((passed / total * 100) if total else 0.0, 2),
        "average_response_time_ms": round(sum(response_times) / len(response_times), 2) if response_times else 0.0,
        "min_response_time_ms": round(min(response_times), 2) if response_times else 0.0,
        "max_response_time_ms": round(max(response_times), 2) if response_times else 0.0,
    }
    report_results = [
        {
            "test_case_id": str(result.test_case_id),
            "passed": result.passed,
            "status_code": result.status_code,
            "response_time_ms": result.response_time_ms,
            "validation": result.validation,
            "error": result.error,
        }
        for result in results
    ]
    recommendations = []
    if failed:
        recommendations.append("Review failed assertions and confirm whether the endpoint contract changed.")
    if not total:
        recommendations.append("Generate and approve test cases before creating an execution report.")

    report = TestingReport(
        user_id=current_user.id,
        workflow_id=workflow_id,
        summary=summary,
        results=report_results,
        recommendations=recommendations,
    )
    session.add(report)
    session.commit()
    session.refresh(report)
    return report


@router.get("/reports/{report_id}/export/pdf")
def export_report_pdf(
    report_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentUser,
) -> Response:
    report = session.get(TestingReport, report_id)
    if not report or report.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Report not found")
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    y = height - 60
    pdf.setTitle(report.title)
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(50, y, report.title)
    y -= 35
    pdf.setFont("Helvetica", 10)
    summary = report.summary
    for label, value in summary.items():
        pdf.drawString(50, y, f"{label}: {value}")
        y -= 18
    y -= 10
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(50, y, "Recommendations")
    y -= 20
    pdf.setFont("Helvetica", 10)
    for recommendation in report.recommendations:
        pdf.drawString(50, y, recommendation[:110])
        y -= 18
    y -= 10
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(50, y, "Results")
    y -= 20
    pdf.setFont("Helvetica", 9)
    for result in report.results[:40]:
        line = (
            f"{'PASS' if result.get('passed') else 'FAIL'} "
            f"status={result.get('status_code')} "
            f"time={result.get('response_time_ms')}ms"
        )
        pdf.drawString(50, y, line)
        y -= 14
        if y < 50:
            pdf.showPage()
            y = height - 50
    pdf.save()
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="apivault-report-{report.id}.pdf"'},
    )


@router.get("/mcp")
def mcp_manifest() -> dict[str, Any]:
    return {
        "name": "apivault-mcp",
        "version": "1.0",
        "tools": [
            "list_api_collections",
            "get_api_endpoint",
            "search_api_documentation",
            "generate_test_cases",
            "execute_approved_test",
            "get_test_results",
            "generate_test_report",
        ],
        "auth": "Bearer JWT",
    }


@router.post("/mcp/tools/invoke")
async def invoke_mcp_tool(
    request: MCPToolRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> dict[str, Any]:
    if request.name == "list_api_collections":
        from app.models import Item
        statement = select(Item).where(Item.owner_id == current_user.id)
        if current_user.is_superuser:
            statement = select(Item)
        return {"collections": [item.model_dump() for item in session.exec(statement).all()]}
    if request.name == "search_api_documentation":
        query = str(request.arguments.get("query", ""))
        context, sources = await _retrieve_context(session, current_user, query, [])
        return {"context": context, "sources": sources}
    if request.name == "get_test_results":
        statement = select(TestExecutionResult).where(TestExecutionResult.user_id == current_user.id)
        return {"results": [item.model_dump() for item in session.exec(statement).all()]}
    if request.name == "get_api_endpoint":
        endpoint = str(request.arguments.get("endpoint", ""))
        if not endpoint.startswith("/"):
            raise HTTPException(status_code=400, detail="Endpoint must be a relative API path")
        return {
            "endpoint": endpoint,
            "collection": "APIvault",
            "authorized": True,
        }
    if request.name == "generate_test_cases":
        requirement = sanitize_prompt(str(request.arguments.get("requirement", "Generate API tests")))
        endpoint = str(request.arguments.get("endpoint", "/api/v1/items"))
        context, sources = await _retrieve_context(
            session,
            current_user,
            f"{requirement} {endpoint}",
            [],
        )
        plan = await llm.generate_test_plan(requirement, endpoint, context)
        return {
            "summary": plan.summary,
            "sources": sources,
            "test_cases": [case.model_dump() for case in plan.test_cases],
        }
    if request.name == "execute_approved_test":
        test_case_id = str(request.arguments.get("test_case_id", ""))
        base_url = str(request.arguments.get("base_url", "http://localhost:8000"))
        try:
            test_id = uuid.UUID(test_case_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="test_case_id must be a UUID")
        test_case = session.get(GeneratedTestCase, test_id)
        if not test_case or test_case.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Test case not found")
        if not test_case.approved:
            raise HTTPException(status_code=409, detail="Human approval is required")
        return {"test_case_id": test_case_id, "approved": True, "base_url": base_url}
    if request.name == "generate_test_report":
        workflow_id = request.arguments.get("workflow_id")
        return await generate_report(
            uuid.UUID(str(workflow_id)) if workflow_id else None,
            session,
            current_user,
        )
    raise HTTPException(status_code=404, detail=f"Unknown MCP tool: {request.name}")
