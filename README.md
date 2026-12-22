# PackIntel: Competitive Analysis PoC

A Python backend that runs a **reusable n8n workflow** to research a company and two competitors,
has **Claude** write an evidence-backed competitive analysis, and emails the report **from each
customer's own connected Gmail account** to a recipient the customer chooses.

```
curl ──Bearer API key──▶ FastAPI ──▶ Postgres (customers, email_connections, analyses, email_deliveries)
                           │  POST webhook (header secret)              ▲ callback (header secret)
                           ▼                                            │
                         n8n: one workflow ─ robots.txt-aware site fetch + Google News RSS ─ Claude ─┘
FastAPI ──Gmail API, customer's own OAuth grant (decrypted in memory only)──▶ recipient
```

- [docs/IMPLEMENTATION_NOTE.md](docs/IMPLEMENTATION_NOTE.md): the short implementation note.
- [docs/samples/](docs/samples): a sample report (JSON and Markdown) and a recorded failure.

## Repository layout

| Path | What |
|---|---|
| `app/` | FastAPI backend (`routes/`, `services/` for n8n/Gmail/report, `templates/`) |
| `n8n/workflows/competitive_analysis.json` | Exported workflow (no secrets; credentials referenced by ID) |
| `n8n/code/*.js`, `n8n/build_workflow.py` | Source of the workflow's Code nodes, and the script that builds the export |
| `scripts/` | `n8n_bootstrap.sh`, `create_customer.py`, `demo.sh` |
| `examples/` | Sample analysis requests for Customer A and Customer B |
| `tests/` | pytest suite (isolation, status flow, callbacks, delivery, OAuth state, citations) |

## Prerequisites

- Docker with Compose v2, plus `python3` and `jq` on the host (used by the scripts).
- An Anthropic API key.
- A Google Cloud project for Gmail OAuth (steps below), two Gmail accounts to act as Customer A's and
  Customer B's senders, and two recipient inboxes you control.

## Setup

### 1. Configure environment

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # run once per random secret
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # TOKEN_ENCRYPTION_KEY (or any 32-byte urlsafe base64)
```

| Variable | Purpose |
|---|---|
| `POSTGRES_PASSWORD` | Postgres password (Compose) |
| `N8N_ENCRYPTION_KEY` | n8n's key for encrypting its stored credentials |
| `N8N_WEBHOOK_SECRET` | Shared secret: backend → n8n webhook (`X-Webhook-Secret`) |
| `N8N_CALLBACK_SECRET` | Shared secret: n8n → backend callback (`X-Callback-Secret`) |
| `ANTHROPIC_API_KEY` | Loaded into an n8n credential only; the backend never reads it |
| `LLM_MODEL` | Claude model, default `claude-sonnet-5-5` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google OAuth client (Web application) |
| `GOOGLE_REDIRECT_URI` | `http://localhost:8000/oauth/google/callback` |
| `TOKEN_ENCRYPTION_KEY` | Fernet key that encrypts stored Gmail refresh tokens |
| `STATE_SIGNING_KEY` | Signs the OAuth `state` parameter |
| `ANALYSIS_TIMEOUT_MINUTES` | Runs with no result after this long are marked failed (default 15) |

### 2. Google Cloud OAuth client (Gmail)

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project.
2. **APIs & Services → Library**: enable the **Gmail API**.
3. **Google Auth Platform → Branding**: set an app name and support email. Under **Audience**,
   choose *External* and leave the publishing status as **Testing**. Add both sender Gmail
   addresses as **Test users**.
4. **Data Access**: add the scopes `.../auth/gmail.send`, `openid` and `.../auth/userinfo.email`.
5. **Clients → Create client**: choose *Web application* and add the authorized redirect URI
   `http://localhost:8000/oauth/google/callback`. Copy the client ID and secret into `.env`.

Limitations of Testing mode:
- Only listed test users can connect.
- The consent screen shows "Google hasn't verified this app". Click *Continue*.
- **Refresh tokens expire after 7 days**. After that, a send fails with `invalid_grant` and the
  customer has to reconnect.

### 3. Start the stack and load the workflow

```bash
docker compose up -d --build          # postgres, n8n (http://localhost:5678), api (http://localhost:8000)
bash scripts/n8n_bootstrap.sh         # imports 3 credentials + the workflow, publishes it
```

The bootstrap script is idempotent, so you can re-run it after changing `.env` or the workflow.
After changing `n8n/code/*.js`, rebuild the export with `python3 n8n/build_workflow.py`.
To view the workflow in n8n's editor, open http://localhost:5678 and create the local owner
account. The API doesn't need this.

### 4. Create the two demo customers

```bash
docker compose exec api python -m scripts.create_customer "Customer A"
docker compose exec api python -m scripts.create_customer "Customer B"
export KEY_A=pk_...   # printed once
export KEY_B=pk_...
```

### 5. Connect each customer's Gmail account

```bash
curl -s -X POST localhost:8000/v1/email-connections/gmail -H "Authorization: Bearer $KEY_A" | jq -r .authorization_url
```

1. Open the URL in a browser, sign in as **Gmail A** and grant "Send email on your behalf".
   The page confirms "Connected …".
2. Repeat with `$KEY_B` and **Gmail B**. Use a private window or another browser profile so
   you're not still signed in as A.
3. Check the connections:

```bash
curl -s localhost:8000/v1/email-connections -H "Authorization: Bearer $KEY_A"
```

## Using the API

Interactive docs: http://localhost:8000/docs

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/email-connections/gmail` | Start a Gmail connection; returns the Google consent URL |
| `GET` | `/v1/email-connections` | The caller's connected sender address and status (never tokens) |
| `POST` | `/v1/analyses` | Submit an analysis → `202 {id, status: "queued"}` |
| `GET` | `/v1/analyses` / `/v1/analyses/{id}` | Status, error, report JSON, delivery attempts |
| `GET` | `/v1/analyses/{id}/report?format=json\|html\|markdown` | The report (409 until completed) |
| `POST` | `/v1/analyses/{id}/deliveries` | Email the report from the caller's Gmail → `201` sent / `502` failed / `409` already sent |

```bash
# Submit (edit recipient_email in the example to an inbox you control first)
ID=$(curl -s -X POST localhost:8000/v1/analyses -H "Authorization: Bearer $KEY_A" \
      -H 'Content-Type: application/json' -d @examples/customer_a_request.json | jq -r .id)

# Poll: queued → running → completed | failed
curl -s localhost:8000/v1/analyses/$ID -H "Authorization: Bearer $KEY_A" | jq '{status, error_stage, error_message}'

# Read the report
curl -s "localhost:8000/v1/analyses/$ID/report?format=html" -H "Authorization: Bearer $KEY_A" > report.html

# Send it from Customer A's Gmail to the analysis' recipient
curl -s -X POST localhost:8000/v1/analyses/$ID/deliveries -H "Authorization: Bearer $KEY_A" | jq
```

Request body (`examples/customer_a_request.json`):

```json
{
  "company": {"name": "Plausible Analytics", "website": "https://plausible.io",
              "description": "Lightweight, privacy-friendly, open-source web analytics (Google Analytics alternative)."},
  "competitors": [{"name": "Fathom Analytics", "website": "https://usefathom.com"},
                  {"name": "Simple Analytics", "website": "https://www.simpleanalytics.com"}],
  "priorities": ["pricing", "positioning", "target_customers"],
  "recipient_email": "manager-a@example.com"
}
```

`priorities` is optional. Allowed values: `pricing`, `features`, `positioning`,
`target_customers`, `go_to_market`. The company needs a `website` or a `description`. There
must be exactly two competitors, each with a website.

### Full demo

```bash
KEY_A=... KEY_B=... bash scripts/demo.sh
# or with your own copies of the request files (real recipient addresses):
KEY_A=... KEY_B=... REQ_A=my_a.json REQ_B=my_b.json bash scripts/demo.sh
```

The script runs both customers through the same workflow, saves the reports to
`docs/samples/`, shows that Customer A gets **404** for Customer B's analysis and delivery, and
sends each report from its own customer's Gmail.

### Failure cases

| Scenario | How to trigger | What the API shows |
|---|---|---|
| LLM unavailable | Put an invalid `ANTHROPIC_API_KEY` in `.env` and re-run `bash scripts/n8n_bootstrap.sh` | Analysis `failed`, `error_stage: "llm"`, message from Anthropic (e.g. `401 … invalid x-api-key`). Recorded in [`docs/samples/failure_llm_unavailable.json`](docs/samples/failure_llm_unavailable.json) |
| Report emailed twice | Repeat `POST …/deliveries` after a successful send | `409`; nothing is sent again |
| n8n down | `docker compose stop n8n`, then submit | Analysis `failed`, `error_stage: "workflow_trigger"` |
| Workflow never calls back | Stop n8n mid-run | `failed`, `error_stage: "timeout"` after `ANALYSIS_TIMEOUT_MINUTES` |
| Email authorization revoked | Remove the app at https://myaccount.google.com/permissions, then deliver | `502`, delivery `failed` (`invalid_grant`); analysis stays `completed`; connection becomes `revoked` |
| Recipient equals sender | Submit with `recipient_email` set to your connected Gmail | `422` |
| Page blocked or unreachable | Automatic | Listed in the report's *Limitations*; the run continues |

## Tests

```bash
docker compose run --rm api pytest -q        # 33 tests, SQLite, fakes for n8n and Gmail
docker compose run --rm api ruff check .
```

## Security notes

- No secrets in the repository, exported workflow, API responses or logs. `.env` is gitignored.
  The workflow export references credentials by ID only.
- Gmail refresh tokens are encrypted at rest with Fernet and decrypted only in memory to send.
  Access tokens are never stored.
- n8n Webhook v2.3 stores the consumed auth header as `**hidden**` in execution history
  (older versions store it in plain text, so the version is pinned).
- The workflow receives no customer ID, recipient address or credentials. It gets only the
  companies to research, the analysis ID and the callback URL.

## What I'd change for production

- Alembic migrations instead of `create_all`.
- A real job queue (or n8n's own retry/queue mode) instead of FastAPI background tasks, and a
  periodic sweep for timed-out runs instead of checking on read.
- A verified Google OAuth app, so refresh tokens don't expire after 7 days.
- A search API for better third-party coverage than Google News.
- Single-use OAuth `state` (it is signed and expires after 10 minutes, but can be replayed
  within that window).
