# Invoice Intake Service

Takes the plain text of an invoice and returns structured fields plus a deterministic decision:
`accepted`, or `rejected` with machine-readable reasons. Claude extracts the fields. Python rules
decide the status. PostgreSQL stores every result, every LLM attempt, its tokens and its cost.

- Spec (source of truth): [`docs/SPEC.md`](docs/SPEC.md)
- Decisions, agent mistakes and corrections: [`NOTES.md`](NOTES.md)

## Prerequisites

- Docker Engine with the Compose v2 plugin (`docker compose version`). Nothing else is needed on
  the host: Python, PostgreSQL and the tests all run in containers.
- An Anthropic API key. Only the `api` service uses it. The test suite never calls the real API.
- Port `8000` free on the host.

## 1. Configure `.env`

```bash
cp .env.example .env
```

Edit `.env` (it is git-ignored; `.env.example` is committed, so keep real values out of it):

| Variable | What to put |
|---|---|
| `ANTHROPIC_API_KEY` | Your key. |
| `POSTGRES_PASSWORD` | Any password. Use letters and digits only, or percent-encode it in the two URLs below. |
| `DATABASE_URL` | Replace `<POSTGRES_PASSWORD>` with the same password. |
| `TEST_DATABASE_URL` | Same replacement. It must point to a database whose name ends in `_test`. |

All other variables have working defaults (model `claude-sonnet-5-5`, effort `low`, 3 attempts,
51200-byte input cap). Compose stops with `required variable ... is missing a value` if a required
one is empty. To check the file without printing any value:

```bash
docker compose config --quiet && echo ".env OK"
```

PostgreSQL applies `POSTGRES_PASSWORD` only when it creates its volume. If you change the password
later, reset the volume (see [Reset](#5-reset)).

## 2. Run

```bash
docker compose up -d --build
```

This starts `db`, runs `migrate` once (`alembic upgrade head`, under a Postgres advisory lock),
then starts `api` on <http://localhost:8000>. Interactive API docs are at
<http://localhost:8000/docs>.

```bash
curl -s localhost:8000/health
```

Expected: `{"status":"ok","database":"ok"}`. A `503` means the database is unreachable.

Submit an invoice (this makes one real LLM call, about $0.01):

```bash
jq -Rs '{invoice_text: ., source_filename: "invoice_01.txt"}' samples_v0.1/invoices/invoice_01.txt | curl -s -X POST localhost:8000/v1/invoices -H 'Content-Type: application/json' -d @- | jq
```

Expected: HTTP `201` with `"status": "accepted"`. Posting the same invoice again returns `200` with
the same `invoice_id` and stores nothing new. Fetch it later with
`curl -s localhost:8000/v1/invoices/<invoice_id>`.

| Response | Meaning |
|---|---|
| `201` | New invoice stored. `status` is `accepted` or `rejected` (with `rejection_reasons`). |
| `200` | Duplicate of a stored invoice (same supplier and invoice number). The existing record is returned. |
| `413` | `invoice_text` is larger than `MAX_INVOICE_TEXT_BYTES` (UTF-8 bytes). No LLM call. |
| `422` | Request body is invalid. |
| `502` | Extraction failed for good: refusal, a second truncation, or a non-retryable API error (400, 401, 403, ...). |
| `503` | Retryable failures (429, 5xx, timeout, malformed reply) used up all attempts. `Retry-After` says when to try again. |

Errors are `application/problem+json` (RFC 7807). Every response carries an `X-Request-ID`
header. Send your own (a UUID) to correlate client and server logs.

Logs are JSON lines that never contain invoice text or extracted values:

```bash
docker compose logs -f api
```

Rejection codes: `MISSING_SUPPLIER_NAME`, `MISSING_INVOICE_NUMBER`, `MISSING_INVOICE_DATE`,
`INVALID_INVOICE_DATE`, `MISSING_CURRENCY`, `INVALID_CURRENCY_CODE`, `MISSING_TOTAL`,
`MISSING_LINE_ITEM_AMOUNT`, `TOTALS_MISMATCH`. Each comes with a message and a `detail` object
holding the evidence (for example the computed and stated totals).

## 3. Test

```bash
docker compose run --rm test
```

Runs the whole `pytest` suite in a container against `invoice_intake_test` (created and migrated
automatically). It needs `db` but not `api`, and makes no LLM calls: the extractor and the
Anthropic client are fakes. Each test runs in a transaction that is rolled back.

Lint and format checks (same image):

```bash
docker compose run --rm --entrypoint ruff test check .
```

```bash
docker compose run --rm --entrypoint ruff test format --check .
```

## 4. Evaluate

Runs the 10 sample invoices in `samples_v0.1/` through the running API (10 real LLM calls, about
$0.08) and prints per-field accuracy against `expected.json`, cost per document and latency:

```bash
docker compose run --rm evaluator
```

Targets: `status` 100%, every other field at least 90%, cost per document at most $0.02, p95
latency at most 10 s.

If the evaluator fails with `Permission denied` on `/samples`, the `samples_v0.1` directories on
your host are not readable by other users (for example `drwx------`). Run it as your own user:

```bash
docker compose run --rm --user "$(id -u)" evaluator
```

The evaluator posts each sample once. A second run returns `200` duplicates and adds no rows.

## 5. Reset

Stop everything and keep the data:

```bash
docker compose down
```

Stop everything and **delete all stored invoices** (the `postgres_data` volume):

```bash
docker compose down -v
```

## Architecture

```mermaid
flowchart LR
  Client -->|POST /v1/invoices| API[api: FastAPI routes]
  API --> SVC[services: InvoiceIntakeService]
  SVC --> EXT[extraction: InvoiceExtractor]
  EXT -->|retry policy| LLM[(Anthropic API)]
  SVC --> VAL[validation: pure rules]
  SVC --> REPO[persistence: repository]
  REPO --> PG[(PostgreSQL)]
  EVAL[evaluator CLI] -->|HTTP| API
```

One request:

1. **API** (`api/`) checks the body, assigns the request ID and calls the service. It holds no
   business logic.
2. **Service** (`services/`) rejects text over the size cap, then asks the extractor for fields.
3. **Extraction** (`extraction/`) calls Claude with a JSON schema for the output. The invoice text is
   wrapped in a data block and treated as untrusted. The retry policy retries 429, 5xx,
   timeouts and malformed replies with jittered backoff, honours `retry-after`, and doubles
   `max_tokens` once on truncation. Each attempt is stored in `extraction_attempts` as it happens.
4. **Validation** (`validation/`) is pure Python: no I/O, no LLM. It decides `status` and the
   rejection reasons. Totals use `Decimal` with a 0.01 tolerance.
5. **Persistence** (`persistence/`) inserts the invoice and its line items in one savepoint with
   `ON CONFLICT DO NOTHING` on (normalised supplier name, invoice number), so concurrent duplicates
   cannot create two rows. Raw text, the raw LLM reply, model, prompt version, tokens and cost are
   stored with each invoice.

Key decisions (full list in the spec):

- The LLM only extracts. A deterministic, tested rule set decides acceptance.
- LLM output is untrusted: schema-constrained, then Pydantic-validated, then business-validated.
- Money is `Decimal` end to end. JSON numbers are strings so no float ever appears.
- Store what was received and derive in separate columns, so invoices can be re-validated if
  the rules change.

Repository layout:

```
src/invoice_intake_service/
  api/          routes, request/response schemas, problem+json handlers, X-Request-ID
  services/     InvoiceIntakeService (orchestration, size cap, attempt storage)
  extraction/   prompt, Claude extractor, retry policy
  validation/   rejection rules
  domain/       Pydantic models and rejection codes (no I/O)
  persistence/  SQLAlchemy tables, repositories, engine/session
  main.py       app factory, /health
migrations/     Alembic (0001 invoices + line items, 0002 extraction attempts)
evaluation/     evaluator CLI: field comparison and accuracy report
tests/          pytest suite with fake extractor and fake Anthropic client
samples_v0.1/   sample invoices and expected.json (read-only test data)
```

Out of scope: authentication, PDF/OCR input, an async queue, a cross-request circuit breaker, a
UI. See the spec for how the design leaves room for them.
