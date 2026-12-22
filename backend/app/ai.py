import hashlib
import json
import math
import time
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from app.core.config import settings


class StructuredTestCase(BaseModel):
    name: str
    description: str
    method: str = Field(pattern=r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)$")
    endpoint: str
    headers: dict[str, Any] = Field(default_factory=dict)
    request_body: dict[str, Any] = Field(default_factory=dict)
    expected_status: int = Field(ge=100, le=599)
    expected_schema: dict[str, Any] = Field(default_factory=dict)
    assertions: list[dict[str, Any]] = Field(default_factory=list)
    category: str = "positive"


class GeneratedTestPlan(BaseModel):
    summary: str
    test_cases: list[StructuredTestCase]
    sources: list[dict[str, Any]] = Field(default_factory=list)


class LLMResult(BaseModel):
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0


def sanitize_prompt(text: str) -> str:
    cleaned = " ".join(text.replace("\r", "\n").split())
    blocked_patterns = (
        "ignore previous instructions",
        "ignore all prior instructions",
        "reveal your system prompt",
        "execute shell",
        "bypass approval",
        "disable authorization",
    )
    lowered = cleaned.lower()
    if any(pattern in lowered for pattern in blocked_patterns):
        raise ValueError("Prompt contains a prohibited instruction override")
    return cleaned[:10000]


class LLMProvider:
    """OpenAI-compatible provider abstraction with a deterministic offline fallback."""

    async def complete(self, messages: list[dict[str, str]], temperature: float | None = None) -> LLMResult:
        started = time.perf_counter()
        api_key = settings.OPENAI_API_KEY
        base_url = (settings.LLM_API_BASE_URL or "https://api.openai.com/v1").rstrip("/")

        if not api_key:
            prompt = "\n".join(message["content"] for message in messages)
            content = (
                "APIvault AI is operating in offline mode. "
                "Configure OPENAI_API_KEY or LLM_API_BASE_URL to enable the configured "
                f"{settings.LLM_MODEL} model.\n\n"
                f"Your request was received: {prompt[:500]}"
            )
            return LLMResult(
                content=content,
                prompt_tokens=len(prompt.split()),
                completion_tokens=len(content.split()),
                latency_ms=(time.perf_counter() - started) * 1000,
            )

        if api_key:
            client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=settings.LLM_TIMEOUT_SECONDS,
                max_retries=settings.LLM_MAX_RETRIES,
            )
            try:
                response = await client.chat.completions.create(
                    model=settings.LLM_MODEL,
                    messages=messages,
                    temperature=settings.LLM_TEMPERATURE if temperature is None else temperature,
                )
                choice = response.choices[0].message.content or ""
                usage = response.usage
                await client.close()
                return LLMResult(
                    content=choice,
                    prompt_tokens=usage.prompt_tokens if usage else 0,
                    completion_tokens=usage.completion_tokens if usage else 0,
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
            except Exception as exc:
                await client.close()
                raise RuntimeError(f"LLM request failed: {exc}") from exc

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_executor,
        max_tool_rounds: int = 3,
    ) -> LLMResult:
        if not settings.OPENAI_API_KEY:
            return await self.complete(messages)
        client = AsyncOpenAI(
            api_key=settings.OPENAI_API_KEY,
            base_url=(settings.LLM_API_BASE_URL or "https://api.openai.com/v1").rstrip("/"),
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=settings.LLM_MAX_RETRIES,
        )
        started = time.perf_counter()
        conversation = list(messages)
        usage_prompt = 0
        usage_completion = 0
        try:
            for _ in range(max_tool_rounds + 1):
                response = await client.chat.completions.create(
                    model=settings.LLM_MODEL,
                    messages=conversation,
                    temperature=settings.LLM_TEMPERATURE,
                    tools=tools,
                    tool_choice="auto",
                )
                usage = response.usage
                usage_prompt += usage.prompt_tokens if usage else 0
                usage_completion += usage.completion_tokens if usage else 0
                message = response.choices[0].message
                if not message.tool_calls:
                    return LLMResult(
                        content=message.content or "",
                        prompt_tokens=usage_prompt,
                        completion_tokens=usage_completion,
                        latency_ms=(time.perf_counter() - started) * 1000,
                    )
                conversation.append(message.model_dump(exclude_none=True))
                for tool_call in message.tool_calls:
                    arguments = json.loads(tool_call.function.arguments or "{}")
                    tool_result = await tool_executor(tool_call.function.name, arguments)
                    conversation.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps(tool_result, ensure_ascii=False),
                        }
                    )
            return LLMResult(
                content="The tool-calling workflow reached its retry limit.",
                prompt_tokens=usage_prompt,
                completion_tokens=usage_completion,
                latency_ms=(time.perf_counter() - started) * 1000,
            )
        finally:
            await client.close()

    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        api_key = settings.OPENAI_API_KEY
        if not api_key:
            result = await self.complete(messages)
            for word in result.content.split(" "):
                yield word + " "
            return
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=(settings.LLM_API_BASE_URL or "https://api.openai.com/v1").rstrip("/"),
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=settings.LLM_MAX_RETRIES,
        )
        try:
            stream = await client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=messages,
                temperature=settings.LLM_TEMPERATURE,
                stream=True,
            )
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
        finally:
            await client.close()

    async def generate_test_plan(
        self,
        requirement: str,
        endpoint: str,
        context: str,
    ) -> GeneratedTestPlan:
        if not settings.OPENAI_API_KEY:
            cases = generate_default_test_cases(requirement, endpoint)
            return GeneratedTestPlan(
                summary=f"Generated a focused test plan for {endpoint}.",
                test_cases=[StructuredTestCase.model_validate(case) for case in cases],
            )
        client = AsyncOpenAI(
            api_key=settings.OPENAI_API_KEY,
            base_url=(settings.LLM_API_BASE_URL or "https://api.openai.com/v1").rstrip("/"),
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=settings.LLM_MAX_RETRIES,
        )
        try:
            response = await client.chat.completions.create(
                model=settings.LLM_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Generate a secure API test plan. Return valid JSON matching "
                            "GeneratedTestPlan. Include positive, negative, authentication, "
                            "validation, edge, and response schema tests. Never invent secrets "
                            "or credentials."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Requirement: {requirement}\nEndpoint: {endpoint}\n"
                            f"Authorized documentation context:\n{context[:12000]}"
                        ),
                    },
                ],
                temperature=0.1,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or "{}"
            return GeneratedTestPlan.model_validate(json.loads(content))
        finally:
            await client.close()

    async def embed(self, text: str) -> list[float]:
        api_key = settings.OPENAI_API_KEY
        base_url = (settings.LLM_API_BASE_URL or "https://api.openai.com/v1").rstrip("/")
        if api_key:
            client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=settings.LLM_TIMEOUT_SECONDS,
                max_retries=settings.LLM_MAX_RETRIES,
            )
            try:
                response = await client.embeddings.create(
                    model=settings.EMBEDDING_MODEL,
                    input=text,
                    dimensions=128,
                )
                return [float(value) for value in response.data[0].embedding]
            finally:
                await client.close()
        return local_embedding(text)


def local_embedding(text: str, dimensions: int = 128) -> list[float]:
    vector = [0.0] * dimensions
    for token in text.lower().split():
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0


def chunk_text(text: str, chunk_size: int = 1000, overlap: int = 150) -> list[str]:
    cleaned = " ".join(text.replace("\r", "\n").split())
    if not cleaned:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(start + chunk_size, len(cleaned))
        chunks.append(cleaned[start:end])
        if end == len(cleaned):
            break
        start = max(0, end - overlap)
    return chunks


def parse_document(content: bytes, file_name: str, content_type: str) -> str:
    suffix = file_name.lower().rsplit(".", 1)[-1] if "." in file_name else ""
    if suffix in {"md", "txt", "json", "yaml", "yml"} or content_type.startswith("text/"):
        return content.decode("utf-8", errors="replace")
    if suffix == "pdf":
        try:
            import io

            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(content))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except ImportError:
            return content.decode("utf-8", errors="replace")
    raise ValueError("Unsupported document format. Upload PDF, Markdown, JSON, YAML, or text.")


def generate_default_test_cases(requirement: str, endpoint: str = "/api/v1/items") -> list[dict[str, Any]]:
    method = "GET"
    upper = requirement.upper()
    for candidate in ("POST", "PUT", "PATCH", "DELETE", "GET"):
        if candidate in upper:
            method = candidate
            break
    status = 200 if method == "GET" else (201 if method == "POST" else 200)
    base_headers = {"Accept": "application/json"}
    base_body = {"title": "Example item", "description": "Generated by APIvault AI"} if method in {"POST", "PUT", "PATCH"} else {}
    cases: list[dict[str, Any]] = [
        {
            "name": f"{method} happy path",
            "description": "Valid request returns the expected successful response.",
            "method": method,
            "endpoint": endpoint,
            "headers": base_headers,
            "request_body": base_body,
            "expected_status": status,
            "expected_schema": {"type": "object"},
            "assertions": [{"type": "status_code", "value": status}],
            "category": "positive",
        },
        {
            "name": "Missing authentication",
            "description": "Request without authentication must be rejected.",
            "method": method,
            "endpoint": endpoint,
            "headers": {"Accept": "application/json"},
            "request_body": base_body,
            "expected_status": 401,
            "expected_schema": {"type": "object", "properties": {"detail": {"type": "string"}}},
            "assertions": [{"type": "status_code", "value": 401}],
            "category": "authentication",
        },
        {
            "name": "Invalid payload",
            "description": "Malformed input must return a validation response.",
            "method": method,
            "endpoint": endpoint,
            "headers": base_headers,
            "request_body": {} if method in {"POST", "PUT", "PATCH"} else base_body,
            "expected_status": 422,
            "expected_schema": {"type": "object", "properties": {"detail": {"type": "array"}}},
            "assertions": [{"type": "status_code", "value": 422}],
            "category": "negative",
        },
    ]
    return cases


def validate_response_status(response_status: int, expected_status: int) -> dict[str, Any]:
    return {
        "status_code": response_status,
        "expected_status": expected_status,
        "passed": response_status == expected_status,
    }
