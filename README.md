# Human in the loop with LangChain middleware

A customer-support agent for **Brightwave Home**, a fictional furniture store. Its assistant, **Mila**,
answers questions from a vector-searched knowledge base, looks up orders and issues refunds. Refunds above
**€50** pause for a person on the team, using LangChain's `HumanInTheLoopMiddleware`. That person
can **approve**, **edit** (change the amount) or **reject** (with a reason that Mila reads). The run
then continues, minutes or hours later and on any server.

- **Backend:** FastAPI, LangChain 1.7 `create_agent`, LangGraph checkpointer, SQLAlchemy, fastembed
- **Frontend:** React, Vite, TypeScript, Tailwind CSS v4: a chat window with Mila's avatar beside a team console
- **LLM:** Groq by default (`openai/gpt-oss-120b`), with Anthropic and OpenAI as options
- **Storage:** one database holds everything: app data, knowledge-base vectors and LangGraph checkpoints.
  SQLite with [sqlite-vector](https://github.com/sqliteai/sqlite-vector) for local development; Postgres
  with [pgvector](https://github.com/pgvector/pgvector) in Docker Compose.

## Screenshots

**A €480 refund waits for a person.** The customer's name is checked against the order, the run
pauses, and the request appears in the review queue with the agent's reason and the order details.
Sam (support agent) may approve only up to €200, so *Approve* is disabled and the card names who can.

![The app with a paused €480 refund: the customer chat on the left shows "Name verified" and "Refund of €480.00 on A-1042, paused: waiting for a person on the team to review it"; the review queue on the right shows the request, the identity check, the order details and disabled Approve button for Sam.](docs/screenshots/review-pending.png)

**After the review.** Lee (team lead) changed the amount to €240. The refund runs with the new
amount, and Mila tells the customer what was actually done.

![After the edit: the chat shows "Refund of €480.00 on A-1042, changed to €240.00 by Lee Novak (Team lead)" and Mila's reply about a partial refund of EUR 240.00.](docs/screenshots/review-edited.png)

## The policy

> Ask a person when **chance of a mistake × cost of that mistake > cost of one review**

A review takes two minutes of a €30/hour person, about €1. At a 2% error rate the break-even refund
is €50, so `REVIEW_ABOVE_EUR=50`. If the error rate falls to 1%, set it to 100.

| Level | In this project |
|---|---|
| Automatic | `search_knowledge_base`, `get_order` (read-only), and refunds ≤ €50 |
| Act, then review | Automatic refunds appear in *Orders & refunds* for sampling |
| Approve first | `issue_refund` above €50 |
| Human only | No tool exists to delete customers, change prices or email everyone |

Who decides, and up to which amount (checked by the API, because the middleware checks only the *shape* of a decision):

| Reviewer | Role | May approve up to |
|---|---|---|
| Sam Ortiz | Support agent | €200 |
| Lee Novak | Team lead | €1,000 |
| Farah Idris | Finance | no limit |

Any reviewer may reject, or lower an amount to within their own limit.

### What the middleware leaves to us, and where it is handled

| Concern | Where |
|---|---|
| Policy (`interrupt_on`, `when`, `per_call`) | `src/hitl/policy.py` |
| A new tool silently skipping review | `tests/test_policy.py` fails if a tool is not classified |
| `when` must be predictable on resume | It reads only the call's arguments |
| Who may answer | `SupportAgentService.decide` checks the reviewer and their limit |
| Double click or crash runs the tool twice | Idempotency key = `runtime.tool_call_id` (unique column), plus a per-thread lock and a "still pending?" check |
| The world changed during the pause | `issue_refund` reloads the order and checks what can still be refunded before paying |
| Silence | A background job rejects requests older than `APPROVAL_TIMEOUT_MINUTES` (default 24 h) with a safe message |
| Audit record | The `approvals` table, plus `logs/audit.jsonl` (see [Logging](#logging)) |
| Is the threshold right? | *Decisions & metrics* tab: approved-unchanged / edited / rejected rates, median wait |
| Several servers | Postgres checkpointer in Docker: a paused run survives a backend restart |

## Customer verification

Before Mila tells anyone about an order, or refunds it, the customer must give the order ID **and
the full name on the order**. This is enforced in the tools, not only in the prompt:

- `get_order(order_id, customer_name)` and `issue_refund(order_id, customer_name, …)` compare the
  name with the order. Case, accents, punctuation and word order are ignored (`chloe martin` matches
  `Chloé Martin`), but the full name is required (`Chloé` alone does not match).
- On a mismatch the model gets **no order details and not the real name**, only "Verification
  failed, ask them to check", so it can't leak what it never saw.
- After **3 failed checks in one conversation** (`MAX_FAILED_VERIFICATIONS`), order tools are locked
  for that conversation and Mila refers the customer to a person. A new conversation starts fresh.
- `issue_refund` verifies again when it runs, so a refund with a wrong name is refused even if a
  reviewer approves it. The review card shows whether the name matches.
- Every check is stored in the `verification_attempts` table and logged as `identity.verified`,
  `identity.verification_failed` or `identity.locked` in `logs/audit.jsonl`.

The chat window lists the **sample orders** (ID, customer, item, amount, and what a refund would
need). Click one to start a message with the right name and ID.

| Order | Customer | Item | Amount | Refund |
|---|---|---|---|---|
| A-1001 | Ana Silva | Linen cushion cover | €19.90 | automatic |
| A-1017 | Ben Carter | Ceramic table lamp | €45.00 | automatic |
| A-1042 | Chloé Martin | Oak dining chair (x4) | €480.00 | team lead |
| A-1055 | Dario Rossi | Wool area rug 200x300 | €1,290.00 | finance |
| A-1063 | Emma Novak | Bamboo bath towel set | €64.50 | 41 days old: store credit |
| A-1078 | Felix Wagner | Cast iron casserole | €129.00 | not delivered yet |
| A-1080 | Grace Lee | Velvet armchair | €349.00 | already refunded |

## Run locally (uv + SQLite)

Requirements: [uv](https://docs.astral.sh/uv/) and Node 20 or newer.

```bash
cp .env.example .env          # already done here: the GROQ_API_KEY was copied from rag-langgraph-qdrant
uv sync

# Option A: one process. Build the UI once and FastAPI serves it.
(cd frontend && npm install && npm run build)
uv run hitl                   # http://localhost:8000

# Option B: hot reload for frontend work
uv run hitl --reload          # API on :8000
cd frontend && npm run dev    # UI on http://localhost:5173 (proxies /api to :8000)
```

Local data lives in `data/`: `app.db` (orders, refunds, approvals and the knowledge-base vectors) and
`checkpoints.db` (paused runs). Delete them to start over. The first start downloads the embedding
model (`BAAI/bge-small-en-v1.5`, about 70 MB of ONNX) into `data/models/`.

## Knowledge base

The help articles in `data/knowledge/*.md` are split on `##` headings, embedded with
[fastembed](https://github.com/qdrant/fastembed) (`BAAI/bge-small-en-v1.5`, 384 dimensions, no
PyTorch) and stored in the `knowledge_chunks` table of the app database:

| | Local (`uv run hitl`) | Docker Compose |
|---|---|---|
| Database | SQLite (`data/app.db`) | Postgres (`pgvector/pgvector:pg17`) |
| Vector search | sqlite-vector extension (`sqliteai-vector`), exact cosine scan | pgvector, HNSW index, cosine |

On startup the table is **synced** with the files: new or edited sections are embedded, removed ones
are deleted, and unchanged ones are left alone. Changing `EMBEDDING_MODEL` re-embeds everything.

**Why not a separate vector database?** The knowledge base is small, and Postgres was already in the
stack. Keeping the vectors next to the orders and checkpoints means one service fewer, one backup and
one connection setting. A dedicated vector store pays off only with a far larger corpus or a
separately scaled search tier.

Local sqlite-vector needs a Python whose `sqlite3` can load extensions. uv's managed Python can;
some system Pythons (such as the one in older macOS releases) cannot, and the app then says so at startup.

## Run with Docker Compose (Postgres + pgvector)

```bash
docker compose up --build
```

| Service | URL |
|---|---|
| Frontend (nginx, proxies `/api`) | http://localhost:8080 |
| Backend (FastAPI, docs at `/docs`) | http://localhost:8000 |
| Postgres | `localhost:5433` (user, password and database are all `hitl`) |

The backend reads API keys from `.env` and gets `DATABASE_URL` from the compose file. The embedding
model is baked into the backend image, so startup needs no download. `docker compose down -v` also
deletes the volumes.

## Try it

1. Click **€19.90 refund (automatic)**. The refund is under the limit, so it runs straight away.
   Or click a sample order card to fill in the name and order ID yourself.
2. Click **New chat**, then **€480 refund (needs review)**. Mila looks up the order, proposes the
   refund and the run **pauses**. The request appears in the *Review queue*.
3. As **Sam**, *Approve* is disabled (above his limit), but you can *Change amount* to €150. Or switch to
   **Lee** and approve the full amount.
4. Try **Reject** with "Outside the 30-day window. Offer store credit." Mila's reply follows your reason.
5. Click **🔒 Wrong name**: Mila refuses to share anything about the order. Three wrong names
   in one conversation lock order lookups.
6. *Decisions & metrics* shows the log and rates. **Run timeout job now** expires pending requests.

## Choosing the LLM

`LLM_PROVIDER` sets the default (`groq`, `anthropic` or `openai`). Add `ANTHROPIC_API_KEY` or
`OPENAI_API_KEY` to `.env` to enable the others. The chat header shows a provider picker for new
conversations. A conversation keeps the model it started with, so a paused run resumes with the same
provider. Model names are set with `GROQ_MODEL`, `ANTHROPIC_MODEL` and `OPENAI_MODEL`.

## Tests

```bash
uv run pytest            # 74 tests, no API key needed (a scripted chat model stands in for the LLM)
# the 8 pgvector variants of the knowledge tests run against a Postgres you point them at:
TEST_POSTGRES_URL=postgresql+psycopg://hitl:hitl@localhost:5433/hitl uv run pytest tests/test_knowledge.py
uv run pytest -m live    # end to end against the real provider (needs GROQ_API_KEY)
```

They cover: every tool is in the policy; threshold edges; approve / edit / reject / under-limit;
reviewer limits (the request stays pending after a refused answer); double click → 409 and one refund;
a newly built agent resuming another's run; timeout → expired and no refund; re-checking the order
after the pause; two refunds in one turn each pausing separately; the HTTP API; knowledge-base
retrieval on both vector stores; the logs (LLM calls, audit trail, request IDs, secret redaction); and customer
verification (name matching, no data leaks on a mismatch, lockout, refunds re-verified).

## Logging

Structured JSON, one object per line, on stdout (for `docker compose logs`, Loki, ELK or CloudWatch)
and in rotating files under `logs/` (20 MB × 10 per file):

| File | Logger | Contains |
|---|---|---|
| `logs/app.jsonl` | all | Everything below, plus HTTP requests, startup and errors with tracebacks |
| `logs/llm.jsonl` | `hitl.llm` | Every chat-model call (`llm.start`, `llm.end`, `llm.error`): model, messages sent, reply, tool calls, token counts, latency. Every tool run (`tool.start`, `tool.end`, `tool.error`) |
| `logs/audit.jsonl` | `hitl.audit` | `conversation.started`, `chat.user_message`, `chat.assistant_reply`, `approval.requested`, `approval.approved` / `edited` / `rejected` / `expired`, `approval.decision_refused` (wrong reviewer, over limit, double click), `refund.issued` / `blocked` / `duplicate_ignored` |

Every line carries `ts` (UTC), `level`, `logger`, `request_id` and `thread_id`, so you can follow one
HTTP request or one whole conversation, including a resume hours later. The request ID comes from
an incoming `X-Request-ID` header (or is generated) and is returned in the response, so a client
error report can be matched to the logs. Decision events record the reviewer's name, role and limit,
the proposed and executed arguments, the reason and the wait time.

```json
{"ts": "2026-12-20T21:49:48.434+00:00", "level": "INFO", "logger": "hitl.audit", "msg": "approval.rejected",
 "request_id": "b4eb02c3…", "thread_id": "033df861…", "event": "approval.rejected", "approval_id": "1e30f31d…",
 "tool": "issue_refund", "decision": "reject", "reviewer_id": "sam", "reviewer_name": "Sam Ortiz",
 "reviewer_role": "Support agent", "reviewer_limit_eur": 200.0,
 "proposed_args": {"amount_eur": 480, "order_id": "A-1042", "reason": "Damaged oak chairs upon delivery"},
 "message": "Ask the customer for a photo of the damage first.", "wait_seconds": 0.3}
```

**Inspecting**

```bash
uv run hitl-trace                    # recent conversations: LLM calls, tokens, reviews
uv run hitl-trace 033df861           # one conversation as a timeline (thread ID prefix works)
uv run hitl-trace 033df861 --full    # … including every message sent to the model
uv run hitl-trace --audit            # every review request, decision and refund

# jq examples
jq 'select(.event | startswith("approval."))' logs/audit.jsonl
jq 'select(.event=="llm.end") | {ts, model, latency_ms, input_tokens, output_tokens}' logs/llm.jsonl
jq -s '[.[] | select(.event=="llm.end") | .total_tokens] | add' logs/llm.jsonl     # total tokens
jq 'select(.level=="ERROR")' logs/app.jsonl
```

**Settings** (`.env`): `LOG_LEVEL` (default `INFO`; `DEBUG` also logs the UI's polling GETs),
`LOG_FORMAT` (`json`, or `text` for a readable terminal; files are always JSON), `LOG_DIR` (empty for
stdout only), `LOG_LLM_CONTENT` (`false` logs message lengths instead of text, for personal-data
policies), `LOG_MAX_CONTENT_CHARS` (truncation, default 4000).

**Safety:** API keys (`gsk_…`, `sk-…`, `sk-ant-…`), bearer tokens and database passwords are redacted
from every line, including tracebacks. The system prompt is logged as a length and hash, not the full
text on every call. Customer messages are personal data: set a retention period for `logs/`, or set
`LOG_LLM_CONTENT=false`. In Docker, `./logs` is mounted into the backend container.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/config` | Company, assistant, providers, threshold, reviewers |
| POST | `/api/chat` | `{message, thread_id?, provider?}`. Returns 409 while a review is pending |
| GET | `/api/conversations[/{thread_id}]` | History, messages and approvals |
| GET | `/api/approvals?status=pending` | Review queue / audit log |
| POST | `/api/approvals/{id}/decision` | `{reviewer_id, decision: approve\|edit\|reject, amount_eur?, message?}` |
| POST | `/api/approvals/expire` | `{older_than_minutes?}`: the timeout job, on demand |
| GET | `/api/orders`, `/api/refunds`, `/api/stats` | Back-office data and metrics |

## Layout

```
src/hitl/
  config.py      settings + reviewers and their limits
  policy.py      HumanInTheLoopMiddleware config (the business rule lives here)
  tools.py       search_knowledge_base, get_order, issue_refund
  identity.py    name ↔ order verification and lockout
  service.py     agent, chat, decisions, permissions, timeouts, stats
  checkpoint.py  SqliteSaver locally, PostgresSaver in Docker
  logging_setup.py  JSON logging, request/thread context, redaction, rotating files
  llm_logging.py LangChain callback handler: every LLM and tool call
  trace.py       `hitl-trace`: read the logs back as a timeline
  knowledge.py   knowledge base: pgvector (Postgres) or sqlite-vector (SQLite), synced from markdown
  embeddings.py  fastembed wrapper
  db.py          SQLAlchemy models + demo orders
  api.py         FastAPI routes
data/knowledge/  markdown help articles (the knowledge base)
frontend/        React + Vite + Tailwind
tests/           pytest
```
