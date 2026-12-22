# APIvault

[Live dashboard](https://apivault-frontend.onrender.com/) · [API documentation](https://apivault-backend.onrender.com/docs) · [API health](https://apivault-backend.onrender.com/api/v1/utils/health-check/)

APIvault is a modern, high-performance full-stack web application built with a Python (FastAPI) backend and a React (TypeScript + Vite + Tailwind CSS) frontend.

## 🚀 Features

- **Backend (API)**
  - ⚡ **FastAPI** for high-performance Python asynchronous API endpoints.
  - 🧰 **SQLModel & Pydantic** for type-safe ORM modeling, validation, and settings management.
  - 💾 **PostgreSQL** database backend with Alembic migrations.
  - 🔑 **JWT Authentication** & secure password hashing with Argon2/Bcrypt.
  - 📧 Automated email flows (Account Creation, Password Recovery) via Jinja2 templates & SMTP.

- **Frontend (Dashboard)**
  - ⚛️ **React 19 & TypeScript** with Vite for lightning-fast development & builds.
  - 🎨 **Tailwind CSS & Radix UI** for accessible, responsive UI components.
  - 🦇 Dark / Light theme support with seamless mode toggling.
  - 📡 Automatically generated type-safe API client via OpenAPI.

- **DevOps & Testing**
  - 🐋 **Docker Compose** setup for seamless local development and production deployments.
  - 🧪 **Pytest & Playwright** for unit, API, and end-to-end integration testing.

---

## 🛠️ Getting Started

### Prerequisites

- [Docker](https://www.docker.com/) and Docker Compose
- [uv](https://github.com/astral-sh/uv) (for local Python package management)
- [bun](https://bun.sh/) or Node.js (for local frontend development)

### Quick Start with Docker

1. Clone the repository and navigate into the project directory:
   ```bash
   cd apivault
   ```

2. Configure environment variables in `.env` if needed:
   Check `.env` for `PROJECT_NAME`, `SECRET_KEY`, and database credentials.

3. Launch the development stack:
   ```bash
   docker compose up -d
   ```

4. Access the applications:
   - **Frontend Dashboard**: `http://localhost:5173`
   - **Backend API Docs**: `http://localhost:8000/docs`
   - **Mailcatcher (Local Email)**: `http://localhost:1080`
   - **Adminer (Database GUI)**: `http://localhost:8080`

---

## 🧪 Testing

### Backend Tests
To run backend unit and integration tests:
```bash
cd backend
uv run pytest
```

### Frontend Tests & Linting
To check types, run linters, or run Playwright tests:
```bash
cd frontend
bun run lint
bun run build
bun run test
```

---

## 📜 License

Private Project.

# APIvault AI

APIvault AI is a full-stack API assistant with JWT authentication, RAG over uploaded API documentation, structured test generation, approval-controlled execution, LangGraph workflow coordination, MCP tool access, and downloadable testing reports.

## Key Features

- FastAPI + SQLModel backend with PostgreSQL/SQLite fallback
- React 19, TypeScript, Vite, Tailwind, Radix UI, and TanStack
- OpenAI-compatible chat and streaming responses
- PDF, Markdown, JSON, YAML, text, and Swagger/OpenAPI imports
- pgvector embeddings and user-isolated semantic retrieval
- Structured generated test cases and approval workflow
- LangGraph state/checkpoint workflow
- Human-approved HTTP test execution with SSRF protections
- FastMCP Streamable HTTP tools
- JSON and PDF reports
- JWT authentication and per-user data isolation

## Architecture

```mermaid
flowchart LR
    User[React Dashboard] -->|JWT| API[FastAPI]
    API --> Auth[JWT Authentication]
    API --> Chat[LLM Provider]
    API --> RAG[RAG Retrieval]
    RAG --> Docs[PostgreSQL Documents]
    RAG --> Vector[pgvector Embeddings]
    API --> Agent[LangGraph Workflow]
    Agent --> Approval[Human Approval]
    Approval --> Executor[Authorized HTTP Executor]
    Executor --> Results[Test Results]
    API --> MCP[FastMCP Server]
```

## RAG Workflow

```mermaid
sequenceDiagram
    User->>Frontend: Uploads API documentation
    Frontend->>Backend: Multipart upload
    Backend->>Backend: Parse, chunk, and embed
    Backend->>PostgreSQL: Store document and vector
    User->>Backend: Sends natural-language question
    Backend->>PostgreSQL: Semantic similarity search
    PostgreSQL-->>Backend: Relevant chunks
    Backend->>LLM: Answer with retrieved context
    LLM-->>User: Grounded answer with sources
```

## LangGraph Workflow

```mermaid
flowchart LR
    A[Planner] --> B[Documentation/RAG]
    B --> C[Test Generation]
    C --> D[Human Approval]
    D -->|Approved| E[Execution]
    D -->|Rejected| F[Stop]
    E --> G[Validation]
    G --> H[Report]
```

## Local Setup

### Option A: Existing local process setup

```bash
cd backend
uv sync
uv run fastapi dev app/main.py --host 127.0.0.1 --port 8000

cd ../frontend
bun install
bun run dev --host 127.0.0.1
```

Open:

- Frontend: `http://127.0.0.1:5173`
- API docs: `http://127.0.0.1:8000/docs`

### Option B: Docker Compose

Docker Compose requires Docker Desktop Compose support and a Traefik external network only for the production labels. Local override includes direct published ports:

```bash
docker compose -f compose.yml -f compose.override.yml up --build
```

The database service is the `pgvector/pgvector:pg18-trixie` image. It exposes PostgreSQL on port 5432 locally.

## Environment Variables

Copy `.env.example` to `.env`.

Required:

```env
PROJECT_NAME=APIvault AI
SECRET_KEY=replace-me
FIRST_SUPERUSER=admin@example.com
FIRST_SUPERUSER_PASSWORD=replace-me
POSTGRES_PASSWORD=replace-me
```

AI configuration:

```env
LLM_PROVIDER=openai
LLM_MODEL=gpt-4o-mini
LLM_API_BASE_URL=https://api.openai.com/v1
OPENAI_API_KEY=
EMBEDDING_MODEL=text-embedding-3-small
AI_ALLOWED_HOSTS=["localhost","127.0.0.1"]
AI_REQUIRE_APPROVAL_FOR_EXECUTION=true
AI_MAX_FILE_SIZE_MB=10
AI_RATE_LIMIT_PER_MINUTE=30
```

Leave `OPENAI_API_KEY` empty to run clearly marked offline fallback responses. Real chat, embeddings, structured test generation, and provider streaming require an API key.

## MCP Integration

The MCP Streamable HTTP endpoint is mounted at:

```text
/mcp
```

Send a valid APIvault JWT in the Bearer header. Supported tools include:

- `list_api_collections`
- `search_api_documentation`
- `generate_test_cases`
- `get_test_results`

REST MCP bridge:

```text
POST /api/v1/ai/mcp/tools/invoke
Authorization: Bearer <JWT>
```

## Essential AI API Routes

- `POST /api/v1/ai/chat`
- `POST /api/v1/ai/chat/stream`
- `POST /api/v1/ai/documents`
- `POST /api/v1/ai/documents/import-openapi`
- `POST /api/v1/ai/documents/search`
- `POST /api/v1/ai/test-cases/generate`
- `POST /api/v1/ai/test-cases/{id}/approve`
- `POST /api/v1/ai/test-cases/{id}/execute`
- `POST /api/v1/ai/reports/generate`
- `GET /api/v1/ai/reports/{id}/export/pdf`

## Testing

```bash
cd backend
uv run pytest
uv run ruff check app tests

cd ../frontend
bun run build
bun run test
```

## Deployment

Set secure production environment variables, use HTTPS, and point `DATABASE_URL` to a PostgreSQL instance with pgvector:

```env
ENVIRONMENT=production
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE
FRONTEND_HOST=https://dashboard.example.com
BACKEND_CORS_ORIGINS=https://dashboard.example.com
OPENAI_API_KEY=your-server-side-key
```

Build and run:

```bash
docker build -f backend/Dockerfile -t apivault-backend .
docker build -f frontend/Dockerfile --build-arg VITE_API_URL=https://api.example.com -t apivault-frontend .
```

The backend container runs migrations and initial-data setup through `scripts/prestart.sh` before startup. Do not commit API keys or database passwords.

## APIvault AI

APIvault AI extends the existing application with an authenticated assistant, RAG document ingestion, test-case generation, approval-controlled execution, testing reports, and an MCP-compatible tool manifest.

### AI environment variables

Copy `.env.example` to `.env` and configure:

- `OPENAI_API_KEY` and `LLM_MODEL` for an OpenAI-compatible chat provider.
- `LLM_API_BASE_URL` for a compatible hosted or local provider.
- `EMBEDDING_MODEL` for embedding generation.
- `AI_ALLOWED_HOSTS` for approved test target hostnames.
- `AI_REQUIRE_APPROVAL_FOR_EXECUTION=true` to require human approval before HTTP test execution.

Without an API key, the assistant and embeddings use safe local deterministic fallback behavior for development. Configure provider credentials for production-quality responses.

### AI API

- `POST /api/v1/ai/chat` - contextual assistant chat
- `POST /api/v1/ai/chat/stream` - server-sent response stream
- `POST /api/v1/ai/documents` - upload and index documentation
- `GET /api/v1/ai/documents/search` - semantic documentation search
- `POST /api/v1/ai/test-cases/generate` - generate structured test cases
- `POST /api/v1/ai/test-cases/{id}/approve` - human approval
- `POST /api/v1/ai/test-cases/{id}/execute` - approved test execution
- `POST /api/v1/ai/reports/generate` - deterministic test report
- `GET /api/v1/ai/mcp` - MCP-compatible tool manifest
- `POST /api/v1/ai/documents/{document_id}/reindex` - rebuild document chunks
- `GET /api/v1/ai/reports/{report_id}/export/pdf` - downloadable PDF report
- `POST /mcp` - official MCP Streamable HTTP transport (Bearer required)

The PostgreSQL service uses the pgvector Docker image. Embeddings are isolated by `user_id`, and document, conversation, test, and report operations enforce authenticated ownership checks.
