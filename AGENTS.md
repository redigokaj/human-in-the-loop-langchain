# AGENTS.md

Guidance for AI coding agents (and people) working on this repository. The README explains what
the project does. This file explains how to change it without breaking what it promises.

## What this is

A support agent ("Mila", for the fictional store Brightwave Home) built with LangChain's
`create_agent` and `HumanInTheLoopMiddleware`. Refunds above `REVIEW_ABOVE_EUR` (default €50)
pause until a reviewer approves, edits or rejects them. FastAPI backend in `src/hitl/`, React +
Vite + Tailwind v4 frontend in `frontend/`.

**The project's whole point is safety around actions.** Treat every change to tools, policy,
decisions, identity checks or logging as security-relevant, and back it with a test.

## Commands

Python 3.13, managed by uv. Node 20+ for the frontend.

```bash
uv sync                                   # install backend deps
uv run hitl                               # API on :8000 (serves frontend/dist if built)
uv run hitl --reload                      # with auto-reload
cd frontend && npm install && npm run dev # UI on :5173, proxies /api to :8000

uv run pytest                             # fast suite, no API key, no network after first run
uv run pytest -m live                     # one end-to-end test against the real LLM (needs GROQ_API_KEY)
TEST_POSTGRES_URL=postgresql+psycopg://hitl:hitl@localhost:5433/hitl \
  uv run pytest tests/test_knowledge.py   # also run the knowledge tests on pgvector

uvx ruff check src tests                  # lint (config in pyproject.toml, line length 100)
cd frontend && npm run build && npm run lint   # type-check + build, oxlint

docker compose up --build                 # Postgres (pgvector) + backend :8000 + frontend :8080
uv run hitl-trace [thread_id] [--audit]   # read logs/*.jsonl as a timeline
```

Before you finish a change, run `uv run pytest`, `uvx ruff check src tests`, and, if you touched
`frontend/`, `npm run build` there. All must pass.

## Layout

| Path | Responsibility |
|---|---|
| `src/hitl/policy.py` | **The review policy**: `interrupt_on`, the `when` predicate, the reviewer-facing `description`, `AUTOMATIC_TOOLS` |
| `src/hitl/tools.py` | `search_knowledge_base`, `get_order`, `issue_refund` |
| `src/hitl/identity.py` | Name ↔ order verification and the per-conversation lockout |
| `src/hitl/service.py` | Agent construction, chat, decisions (reviewer limits, idempotent resume), expiry job, stats, audit events |
| `src/hitl/api.py` | FastAPI routes, request-ID middleware, startup (lifespan) |
| `src/hitl/config.py` | Settings (env / `.env`) and the `REVIEWERS` table with approval limits |
| `src/hitl/db.py` | SQLAlchemy models and demo-order seeding |
| `src/hitl/checkpoint.py` | LangGraph checkpointer: SQLite locally, Postgres in Docker |
| `src/hitl/knowledge.py`, `embeddings.py` | Knowledge base: pgvector or sqlite-vector, fastembed embeddings, sync from `data/knowledge/*.md` |
| `src/hitl/llm.py` | Chat model factory (Groq, Anthropic, OpenAI) |
| `src/hitl/logging_setup.py`, `llm_logging.py`, `trace.py` | JSON logs, LLM callback logging, `hitl-trace` |
| `frontend/src/components/` | `ChatWindow`, `ReviewQueue`, `Panels` (orders, metrics), `Avatar` |
| `tests/` | pytest; `conftest.py` has the scripted chat model and fixtures |

## Invariants: do not break these

1. **Every tool is classified.** A tool not listed in `policy.interrupt_on` runs *without review*.
   A new tool goes either into `interrupt_on` or into `AUTOMATIC_TOOLS` (read-only, harmless
   only). `tests/test_policy.py::test_every_tool_is_classified` enforces this. Never weaken that
   test to make it pass.
2. **Human-only actions get no tool.** No tools that delete customers, change prices or email
   everyone. Don't add them, not even behind an approval.
3. **`when` decides from the tool call's arguments only.** It runs again on resume; if it reads the
   clock, the database or anything that can change, a reviewer's answer (even a reject) can be
   skipped. Put changing lookups in the tool or in `description`.
4. **Checks that matter live in the tools, not in the prompt.** Identity verification and the
   "is the order still refundable?" check run inside `get_order` / `issue_refund`. The system
   prompt may describe them, never replace them. On a failed verification the tool returns no
   order data and never the real customer name.
5. **`issue_refund` re-verifies and re-checks at execution time**, because approval can come hours
   later. Keep the idempotency key (`runtime.tool_call_id`, unique column) so a retry or double
   click never pays twice.
6. **The API checks the person, not just the decision's shape.** `service._decide` validates the
   reviewer and `REVIEWERS[...].limit_eur` (on the *executed* amount for edits) **before**
   `Command(resume=...)`. A refused decision must leave the request pending.
7. **Silence is never approval.** Expiry rejects (status `expired`) with a message for the model.
8. **No chat while a review is pending.** `chat()` returns 409, because the thread ends in a tool
   call without a result and providers reject such histories. Resume with the provider the
   conversation started with (`Conversation.provider`).
9. **Every decision and refund is audited.** Use `service.audit(...)` / the `hitl.audit` logger with
   a structured `event`. New outcomes need new audit events and a test in `tests/test_logging.py`.
   Never log secrets; `logging_setup.redact` must keep covering new credential formats.

## Testing conventions

- Tests never need an API key. `tests/conftest.py` provides `ScriptedChatModel` (replays tool calls),
  helpers `call(...)`, `say(...)`, `echo_last_tool()`, a `FakeKB`, the `harness` fixture (services
  sharing one DB and checkpointer, like two servers) and `make_client` for HTTP tests.
- Scripted `get_order` / `issue_refund` calls must include `customer_name` matching the seeded
  order (see `db.seed_orders`), or verification fails.
- Test the safety property, not the wording: "no refund before a decision", "refused decision stays
  pending", "nothing leaked on a wrong name". The live test checks only that a large refund pauses.
- Knowledge tests download the embedding model once into `data/models/`; they skip if it is
  unavailable.

## Gotchas

- **No migrations.** `db.configure()` calls `create_all`, which adds new tables but never new
  columns. Prefer a new table over a new column on an existing one. Otherwise, delete
  `data/app.db` locally and tell the user that Docker needs `docker compose down -v`.
- **sqlite-vector needs a Python whose `sqlite3` can load extensions.** uv's managed Python works.
- **`vector_init` is per connection**; `SqliteVectorKnowledgeBase._prepare` calls it before every
  vector query (it is idempotent and cheap). Keep that when adding queries.
- **Changing `EMBEDDING_MODEL` re-embeds everything** on next start; also set `EMBEDDING_DIM`.
  Changing the dimension on Postgres requires dropping `knowledge_chunks`.
- **Model replies vary.** With real models, damaged-item refunds are often preceded by "please send a
  photo" (the policy says so). Demo prompts mention a photo for that reason.
- Local data (`data/*.db`, `data/models/`, `logs/`) is generated and git-ignored; delete it to reset.
- Don't commit `.env` (it holds API keys).

## Style

- Python: type hints, `from __future__ import annotations`, ruff rules `E, F, I, UP, B`, line length
  100. Keep modules small and single-purpose; reuse `db.session()`, `service.audit()`,
  `identity.verify_customer()` and `knowledge.split_markdown()` rather than duplicating them.
- Frontend: function components, Tailwind utility classes, API calls only through `frontend/src/api.ts`.
- Docs and UI text: short sentences, plain words, amounts as `€480.00` in the UI and `EUR 480.00`
  in tool results.
- When behaviour changes, update `README.md` (and this file if an invariant or command changes).
