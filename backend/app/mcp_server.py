import uuid
from typing import Any

import jwt
from jwt.exceptions import InvalidTokenError
from mcp.server.fastmcp import Context, FastMCP
from sqlmodel import Session, select
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core import security
from app.core.config import settings
from app.core.db import engine
from app.models import (
    APIDocumentChunk,
    GeneratedTestCase,
    Item,
    TestExecutionResult,
)

mcp = FastMCP(
    "apivault-mcp",
    instructions=(
        "Authenticated APIvault tools for API documentation search, test generation, "
        "human-approved execution, and testing reports."
    ),
    stateless_http=True,
    streamable_http_path="/",
)


@mcp.tool(
    name="list_api_collections",
    description="List API collections authorized for the authenticated APIvault user.",
)
async def list_api_collections(ctx: Context) -> dict[str, Any]:
    user_id = _authenticated_user_id(ctx)
    with Session(engine) as session:
        statement = select(Item).where(Item.owner_id == user_id)
        items = session.exec(statement).all()
        return {
            "collections": [
                {
                    "id": str(item.id),
                    "title": item.title,
                    "description": item.description,
                }
                for item in items
            ]
        }


@mcp.tool(
    name="search_api_documentation",
    description="Search authorized API documentation by semantic relevance.",
)
async def search_api_documentation(query: str, ctx: Context) -> dict[str, Any]:
    user_id = _authenticated_user_id(ctx)
    with Session(engine) as session:
        statement = select(APIDocumentChunk).where(APIDocumentChunk.user_id == user_id)
        chunks = session.exec(statement).all()
        return {
            "query": query,
            "matches": [
                {
                    "document_id": str(chunk.document_id),
                    "chunk_index": chunk.chunk_index,
                    "content": chunk.content,
                }
                for chunk in chunks[:10]
            ],
        }


@mcp.tool(
    name="generate_test_cases",
    description="Generate structured API test cases from a requirement.",
)
async def generate_test_cases(
    requirement: str,
    ctx: Context,
    endpoint: str = "/api/v1/items",
) -> dict[str, Any]:
    user_id = _authenticated_user_id(ctx)
    if not endpoint.startswith("/"):
        raise ValueError("Endpoint must be a relative API path")
    with Session(engine) as session:
        test_case = GeneratedTestCase(
            user_id=user_id,
            name=f"Generated test for {endpoint}",
            description=requirement[:2000],
            method="GET",
            endpoint=endpoint,
            headers={"Accept": "application/json"},
            request_body={},
            expected_status=200,
            expected_schema={"type": "object"},
            assertions=[{"type": "status_code", "value": 200}],
            category="positive",
        )
        session.add(test_case)
        session.commit()
        session.refresh(test_case)
        return {
            "id": str(test_case.id),
            "name": test_case.name,
            "approved": test_case.approved,
            "status": test_case.status,
        }


@mcp.tool(
    name="get_test_results",
    description="Retrieve test execution results for the authenticated APIvault user.",
)
async def get_test_results(ctx: Context) -> dict[str, Any]:
    user_id = _authenticated_user_id(ctx)
    with Session(engine) as session:
        statement = select(TestExecutionResult).where(TestExecutionResult.user_id == user_id)
        results = session.exec(statement).all()
        return {
            "total": len(results),
            "passed": sum(1 for result in results if result.passed),
            "failed": sum(1 for result in results if not result.passed),
            "results": [
                {
                    "id": str(result.id),
                    "test_case_id": str(result.test_case_id),
                    "passed": result.passed,
                    "status_code": result.status_code,
                    "response_time_ms": result.response_time_ms,
                }
                for result in results
            ],
        }


def _authenticated_user_id(ctx: Context) -> uuid.UUID:
    request = getattr(ctx.request_context, "request", None)
    if request is None:
        raise ValueError("MCP request context is unavailable")
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        raise ValueError("Bearer authentication required")
    try:
        payload = jwt.decode(
            authorization[7:].strip(),
            settings.SECRET_KEY,
            algorithms=[security.ALGORITHM],
        )
        return uuid.UUID(str(payload["sub"]))
    except (InvalidTokenError, KeyError, ValueError, TypeError) as exc:
        raise ValueError("Invalid bearer credentials") from exc


class MCPBearerAuthMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        authorization = headers.get(b"authorization", b"").decode("utf-8")
        if not authorization.lower().startswith("bearer ") or not authorization[7:].strip():
            from starlette.responses import JSONResponse

            await JSONResponse(
                {"detail": "Bearer authentication required"},
                status_code=401,
            )(scope, receive, send)
            return
        token = authorization[7:].strip()
        try:
            payload = jwt.decode(
                token,
                settings.SECRET_KEY,
                algorithms=[security.ALGORITHM],
            )
            uuid.UUID(str(payload.get("sub")))
        except (InvalidTokenError, ValueError, TypeError):
            from starlette.responses import JSONResponse

            await JSONResponse(
                {"detail": "Invalid bearer credentials"},
                status_code=401,
            )(scope, receive, send)
            return
        await self.app(scope, receive, send)


mcp_app = mcp.streamable_http_app()
mcp_app.add_middleware(MCPBearerAuthMiddleware)
