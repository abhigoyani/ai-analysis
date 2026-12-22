# Implementation note

## Architecture

FastAPI + Postgres backend, one n8n workflow, Claude for the analysis, Gmail API for delivery.

1. `POST /v1/analyses` validates the request, saves an analysis as `queued` and triggers the
   n8n webhook from a background task. When n8n accepts it (202 + execution id), the analysis
   becomes `running`.
2. n8n collects public pages and news for the three companies, then makes one Claude call.
3. n8n posts the report (or a failure) to `/internal/n8n/callback`. The backend validates it
   against the report schema, checks the citations and stores it.
4. `POST /v1/analyses/{id}/deliveries` emails the report from the caller's own Gmail.

I used a callback rather than polling n8n: the result arrives once, already in my own schema,
and I don't need an n8n API key. A timeout catches runs whose callback never arrives.

Postgres because the core of the problem is ownership (customer → analysis → delivery), which
is relational. The request and report themselves are stored as JSONB.

## Research sources

For each company the workflow reads `robots.txt`, fetches the homepage and up to six key pages
linked from it (pricing, features, solutions, customers, about, comparison pages), and runs
one Google News RSS query. Requests are rate-limited (3 per second) and use an honest
User-Agent. Nothing behind a login or bot protection is fetched.

Limitations: pages rendered only by JavaScript give little text, Google News is the only
third-party source, and each page is capped at 6,000 characters (long pages keep the
pricing-related lines). Anything that couldn't be fetched is listed in the report.

## LLM approach

One Claude call (`claude-sonnet-5-5`, configurable) with structured output. The JSON schema
comes from the `ReportContent` Pydantic model and is sent with every run, so n8n never holds
its own copy.

Every collected document gets an id (S1, S2, …). The model cites ids rather than URLs, and
each claim is marked as sourced, interpretation, or not found in the collected sources. When
the callback arrives, the backend drops citations to ids that don't exist and downgrades any
"sourced" claim left without a source. The prompt treats scraped text as untrusted data and
asks for implications and recommendations, not a summary of websites.

The HTML/Markdown report is rendered by the backend from the JSON (raw HTML disabled), so the
model only decides content, never markup.

## Workflow reuse

There is one workflow and one webhook. Everything run-specific (analysis id, companies,
priorities, model, report schema, callback URL) arrives in the payload. There are no
per-customer branches or copies.

## Customer isolation

Customers authenticate with an API key; only its SHA-256 hash is stored. Every query is
scoped to the authenticated customer, and another customer's analysis returns 404, exactly
like a missing one. Request bodies reject unknown fields, so a caller can't pass
`customer_id` or a sender. n8n never receives the customer id, the recipient or any email
credential.

## Sender and recipient handling

Each customer connects their own Gmail through the OAuth web flow. The `state` parameter is
signed, expires after 10 minutes and carries the customer id, so the Google account can only
attach to the customer who started the flow. The sender address comes from Google, not from
user input. Scope is `gmail.send` only.

At delivery the sender is always the authenticated customer's connection. The recipient is
stored per analysis and must differ from the sender. A report is emailed at most once
(a partial unique index on the deliveries table); failed attempts can be retried.

## Credential protection

Secrets live in `.env` (git-ignored); `.env.example` has names only. The exported workflow
references n8n credentials by id, and the bootstrap script loads their values from `.env`.
Gmail refresh tokens are encrypted with Fernet and only decrypted in memory to send. The
callback secret is compared in constant time. The Webhook node (v2.3) stores its auth header
as `**hidden**` in n8n's execution history.

## Error and status handling

Analysis states: `queued → running → completed | failed`. A failed analysis records where it
failed (`workflow_trigger`, `research`, `llm`, `llm_output`, `report_validation`, `timeout`)
and the error message. A late or duplicate callback never overwrites a final state.

Delivery has its own record and status (`sending → sent | failed`). It is only marked sent when
Gmail returns a message id; otherwise the endpoint returns 502 with the error and the analysis
stays `completed`. An `invalid_grant` from Google marks the connection revoked so the customer
knows to reconnect.

Blocked or unreachable pages don't fail the run; they appear in the report's limitations.
