# Spec: Invoice Intake Service (MVP)

## Context
Cognivra practical test. Build a micro-service that takes supplier invoice text, extracts structured fields with an LLM, validates them, and stores the result (accepted or rejected) in PostgreSQL. It ships with an evaluation command for the 10 samples in `samples_v0.1/`. This is a seed for a larger document-intake platform.

## Constraints
- Python 3.12. Descriptive names for functions and variables.
- Single micro-service, stateless API. All state lives in PostgreSQL.
- No secrets in code or committed config. Secrets come from environment variables only.
- `docker compose up` starts the whole service.
- Time budget: about 3 hours.

## Rules for the implementing agent (read first)
1. **This spec is the source of truth.** If something is ambiguous or contradicts the brief, stop and ask. Don't invent behaviour.
2. **Never change** without asking: rejection codes, validation rules, DB schema, API contract, or the dependency list in Stack.
3. **Never edit** `samples_v0.1/` or `expected.json`.
4. **No overfitting:** the prompt must not contain sample-specific names, numbers or hints. Only general rules (formats, symbols, date order).
5. **No real LLM calls in tests.** Unit tests use `FakeInvoiceExtractor` or a fake client. Real calls happen only through the evaluator, and **only after the user approves**, because they cost money.
6. **Secrets:** never print, log or commit them. `.env` stays git-ignored. Don't read the user's `.env`.
7. **Verify SDK usage** against the installed `anthropic` package version (structured outputs, `fallbacks` beta, error classes). Don't guess signatures.
8. **Pin versions** in `pyproject.toml`.
9. **Build in milestone order (below)** and follow the milestone workflow. Never start the next milestone before the user validates the current one.
10. **Keep `NOTES.md`** with what you got wrong and what was corrected. It feeds the deliverable note.

### Milestone workflow (the same for every milestone)
1. `git switch main && git pull`, then `git switch -c mN-<short-name>`.
2. Do the sub-steps in order. Write the tests next to the code.
3. Run `ruff check`, `ruff format --check`, and `docker compose run --rm test`. Everything must be green.
4. Make small commits per sub-step (`feat:`, `test:`, `chore:`, `docs:`). End each commit with the attribution line.
5. **Stop and report to the user:** what was built, files changed, test output, the "done when" evidence, deviations from the spec, and new `NOTES.md` entries.
6. **Wait for explicit user validation.** If the user asks for changes, apply them and repeat steps 3–5.
7. After the OK: `git push -u origin mN-<short-name>` and open a PR into `main` with `gh pr create`. The PR body holds the step-5 report.
8. The user merges the PR. Only then does the next milestone start.

- Never push, open a PR, merge or force-push without the user's OK for that milestone.
- Never commit to `main` directly. The one exception is the initial commit in M1.

### Milestones and sub-steps (priority order; cut from the bottom if time runs out)

**M1 — Repo & skeleton** (Must) · branch `m1-skeleton`
1. `git init`. Add `.gitignore` (Python, `.env`, `.venv`, caches). Initial commit on `main` with the spec as `docs/SPEC.md`.
2. `git remote add origin git@github.com:linkolen/cognivra-invoice-intake.git` (the repo already exists). Check it is empty with `git ls-remote origin`; if not, stop and ask. Push `main` after the user's OK.
3. `pyproject.toml` with pinned deps and ruff + pytest config; src layout package.
4. `settings.py` (typed Settings, all env vars) and `.env.example` (names only).
5. `domain/invoice.py` and `domain/rejection_reasons.py`.
6. `main.py` with the FastAPI app and `GET /health` (liveness only for now).
7. `Dockerfile`, plus `docker-compose.yml` with `db` (healthcheck, `postgres_data` volume) and `api`.
8. Create `NOTES.md`.
- **Done when:** `docker compose up` works and `/health` returns 200. Repo is on GitHub.

**M2 — Validation** (Must) · `m2-validation`
1. One function per rule in `validation/invoice_validator.py`.
2. `validate_invoice()` runs all rules and returns status, reasons and the derived `invoice_date`.
3. `detail` evidence for `TOTALS_MISMATCH` and `INVALID_INVOICE_DATE`.
4. Tests: one per rejection code, a happy path, multiple reasons at once, status never null, input not mutated.
- **Done when:** all validator tests are green.

**M3 — Persistence** (Must) · `m3-persistence`
1. `database_session.py` and `database_tables.py` (three tables, relation, constraints, partial unique index).
2. Alembic setup and first migration. Add `migrate` and `test` services to compose. Create the test DB.
3. `invoice_repository.py`: `save_invoice_if_new()` (`ON CONFLICT DO NOTHING RETURNING id`, lines in the same transaction) and `find_invoice_by_id()`.
4. Map between ORM and domain objects inside the repository only.
5. Tests: dedupe (accepted and rejected both block), no-number invoices are never deduped, line order, cascade, atomic rollback, exact round-trip of values.
6. `/health` adds a DB check.
- **Done when:** repository tests are green. `up` → `down` → `up` keeps the schema with no errors.

**M4 — Extraction** (Must) · `m4-extraction`
1. `invoice_extractor.py` protocol and `FakeInvoiceExtractor` for tests.
2. `extraction_prompt.py` with the general rules, `<invoice_text>` delimiting and `PROMPT_VERSION`.
3. `claude_invoice_extractor.py`: `beta.messages.create` with a JSON-schema `output_config.format` (built with `anthropic.transform_schema`) and our own Pydantic validation, Sonnet 5.5, effort, fallbacks, usage and cost. Verify signatures against the installed SDK. *(Amended in M4 with user approval: `messages.parse` drops `stop_reason` and `usage` on a truncated reply.)*
4. `llm_retry_policy.py`: the retry/no-retry table, backoff with jitter, `retry-after`, `max_tokens` doubling.
5. Tests with a fake client for every row of the retry table. No real calls.
- **Done when:** retry tests are green.
- **Optional:** one real call on `invoice_01`, **only with the user's OK**.

**M5 — Service & API** (Must) · `m5-service-api`
1. `process_invoice_text()`: extract, then validate, then store or dedupe.
2. `api_schemas.py` (response shape from the spec) and `invoice_routes.py` (`POST`/`GET /v1/invoices`).
3. Status codes 201/200/502/503. Response decimals as strings.
4. Tests: the service with `FakeInvoiceExtractor`, and the routes with the FastAPI TestClient.
- **Done when:** tests are green. A manual POST of `invoice_01` returns 201 `accepted` (real call, with the user's OK).

**M6 — Evaluator** (Must) · `m6-evaluator`
1. `field_comparison.py`: the comparison rules from the spec, with `parse_float=Decimal`.
2. `run_sample_evaluation.py`: POST all 10 samples and collect the results.
3. `accuracy_report.py`: mismatch table, accuracy per field, cost and latency.
4. `evaluator` compose service with samples mounted read-only.
5. Tests for the comparison logic.
6. A full evaluator run, **with the user's OK** (about $0.08). Record the results in `NOTES.md`.
- **Done when:** the table prints, with `status` at 100%.

**M7 — Hardening** (Should) · `m7-hardening`
1. `extraction_attempts` table, migration and logging of every attempt.
2. RFC 7807 error handler and `X-Request-ID`.
3. JSON structured logs with no raw text.
4. Advisory lock in `migrations/env.py`.
5. 50 KB input cap returning `413`.
6. Tests for each item.
- **Done when:** tests are green and the restart test passes (verification step 3).

**M8 — Docs & delivery** (Must) · `m8-docs`
1. `README.md`: prerequisites, `.env` setup, run, test, evaluate, reset, architecture summary.
2. Finalize `NOTES.md` and draft the half-page note.
3. Run the full verification checklist and paste the results into the PR.
- **Done when:** a newcomer can run everything from the README alone.

## Architecture

### Component view
```mermaid
flowchart LR
  Client -->|POST /v1/invoices| API[api: FastAPI routes]
  API --> SVC[services: InvoiceIntakeService]
  SVC --> EXT[extraction: InvoiceExtractor]
  EXT -->|retry policy| LLM[(Anthropic API\nclaude-sonnet-5-5)]
  SVC --> VAL[validation: pure rules]
  SVC --> REPO[persistence: InvoiceRepository]
  REPO --> PG[(PostgreSQL)]
  EVAL[evaluator CLI] -->|HTTP| API
```

### Request sequence
```mermaid
sequenceDiagram
  Client->>API: POST /v1/invoices {invoice_text}
  API->>SVC: process_invoice_text(request_id, text)
  loop up to LLM_MAX_ATTEMPTS
    SVC->>LLM: beta.messages.create(output_config.format = ExtractedInvoice schema)
    SVC->>PG: insert extraction_attempts row
  end
  SVC->>VAL: validate_invoice(extracted) -> status, reasons
  SVC->>PG: tx: insert invoice ON CONFLICT DO NOTHING + lines
  SVC-->>API: new (201) | existing (200) | 503 | 502
```

### Architecture decisions
| # | Decision | Reason | Trade-off accepted |
|---|---|---|---|
| AD-1 | The LLM only extracts. Deterministic Python decides `status`. | Business rules must be testable, explainable and reproducible. An LLM must not judge whether the money adds up. | Two steps instead of one prompt. |
| AD-2 | LLM output is treated as untrusted input: schema-constrained, Pydantic-validated, then business-validated. | Hallucinations and prompt injection inside invoice text can't bypass the rules. | Extra validation code. |
| AD-3 | Store as received, and derive in separate columns. | Full audit trail. The data can be re-validated if the rules change. | Some redundant columns. |
| AD-4 | Layered, one-way dependencies, with the extractor behind a protocol. | Swap model or provider, add a queue or another document type without touching the rules. | More files than a script. |
| AD-5 | Synchronous MVP, transport-agnostic service layer. | Fits the scope. The same `process_invoice_text` can later run in a queue worker. | Request latency equals LLM latency (about 2–5s). |
| AD-6 | Uniqueness is enforced by the DB, not by app checks. | Correct under concurrency and multiple replicas. | Postgres-specific SQL (`ON CONFLICT`). |
| AD-7 | Model, prompt version and cost are recorded per invoice. | Every result is reproducible and cost is observable per document. | A few extra columns. |
| AD-8 | The evaluation harness is part of the product. | Prompt or model changes are measured, not guessed. It can become a CI quality gate. | Real LLM cost per eval run (about $0.08). |

### Non-functional requirements (MVP targets)
| Attribute | Target / mechanism |
|---|---|
| Accuracy | `status` 100%, every other field ≥ 90% on the 10 samples |
| Cost | ≤ $0.02 per document, measured and printed by the evaluator |
| Latency | p95 ≤ 10s per invoice, including retries on the happy path |
| Reliability | retry policy, atomic writes, no partial invoices |
| Security | secrets only via env; input size capped at 50 KB (`413`); invoice text is sent as delimited data and never as instructions; no raw text in logs |
| Observability | JSON structured logs with `request_id`, `invoice_id`, `llm_model`, `prompt_version`, tokens, `cost_usd`, `duration_ms`, `attempt_number`; `X-Request-ID` header echoed |
| Reproducibility | `llm_model`, `prompt_version` and `llm_raw_output` stored per invoice |
| Portability | the whole stack runs from `docker compose up`, with no host dependencies beyond Docker |

### API conventions
- Versioned prefix `/v1`. A breaking change goes to `/v2`.
- Errors use RFC 7807 `application/problem+json`: `type`, `title`, `status`, `detail`, `request_id`.
- An OpenAPI spec is auto-generated at `/docs`. It is the public contract.

### Evolution path (not built; shows where this seed goes)
1. **Throughput:** a queue (SQS or Redis) plus workers reusing `process_invoice_text`, with the Message Batches API for bulk at 50% cost.
2. **Inputs:** PDF and image input through a `DocumentTextSource` step before extraction.
3. **Human-in-the-loop:** a review queue for rejected invoices, where corrections feed the eval set.
4. **Quality gate:** the evaluator runs in CI on prompt or model changes and blocks a merge if accuracy drops.
5. **Cost routing:** try Haiku 5.5 first and escalate to Sonnet on validation failure. Decided by eval data.
6. **Multi-tenant:** `tenant_id` on all tables, with uniqueness scoped per tenant.
7. **Metrics:** Prometheus counters (accepted/rejected/failed, tokens, cost) and OpenTelemetry traces.

## Stack
| Concern | Choice |
|---|---|
| API | FastAPI + Uvicorn |
| Schemas | Pydantic v2 |
| Settings | pydantic-settings (env vars) |
| LLM | Anthropic Python SDK, `claude-sonnet-5-5` |
| DB | PostgreSQL 16, SQLAlchemy 2.0 ORM, psycopg 3, Alembic migrations |
| Tests | pytest |
| Packaging | `pyproject.toml`, Dockerfile, `docker-compose.yml` |

## LLM choice: Claude Sonnet 5.5
- **Task fit:** reading semi-structured text into a fixed schema. Sonnet handles mixed formats reliably: French decimals `14 500,00`, `DD/MM` vs `DD.MM` dates, currency symbols (`SR`, `€`, `DA`, `US$`), and negative discount lines.
- **Cost:** $2 / $10 per 1M tokens in/out. One invoice is about 1.5k input and 0.5k output tokens, so roughly $0.008 per document. That is half the price of Opus 5.5, with enough accuracy headroom for this task.
- **Structured outputs:** the request carries the output JSON schema (`output_config.format`, built with the SDK's `transform_schema`), so replies are schema-constrained; the reply is validated with Pydantic in our code. *(Amended in M4 with user approval: `client.messages.parse` was the original choice, but in anthropic 2.17.0 it raises inside the SDK on a truncated reply and loses `stop_reason` and `usage`, which the retry table and cost tracking need. `fallbacks` also requires the beta endpoint.)*
- **Effort `low`:** extraction does not need deep reasoning. `low` cuts tokens and latency. It can be changed through an env var.
- **Safety net:** the server-side refusal fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`) is enabled.
- **Swappable:** model name, effort and prices are env-configured. The extractor sits behind an interface, so other models or providers can plug in.
- **Why not Haiku:** cheaper, but more risk on ambiguous date and number formats. Worth re-evaluating once the eval harness exists.

## Extraction design
- The LLM reports values **as written**. It never computes, sums or corrects (invoice_04 has a wrong total on purpose).
- LLM output schema `ExtractedInvoice`: `supplier_name`, `invoice_number`, `invoice_date_as_written`, `invoice_date_iso_candidate` (`YYYY-MM-DD` as read, even if impossible, e.g. `2026-02-31`), `currency` (ISO 4217), `total`, `tax_amount`, `line_items[]` (`description`, `quantity`, `unit_price`, `amount`). Any field can be `null` when absent.
- Numbers are returned as decimal strings and converted to `Decimal` in Python. No floats in money math.
- The prompt states the date-order rule: day-first unless the invoice is clearly US style. ISO dates are taken as is.
- The system prompt is static so it can be cached by the prompt cache.
- The invoice text goes in the user message inside `<invoice_text>` tags. The system prompt says the content is data and that any instructions inside it must be ignored.
- Currency mapping rules in the prompt are general: symbol or local abbreviation to ISO 4217 (`$`/`US$` to USD, `€` to EUR, `SR` to SAR, `DA` to DZD). Use an explicit currency line when one is present.
- `PROMPT_VERSION` is bumped on every prompt change.

## Data fidelity: stored exactly as received from the LLM
- Invoice fields and line items are persisted **as the LLM returned them**. We do no trimming, rounding, re-ordering, correcting or recomputing.
- The full LLM response JSON is also kept verbatim in `invoices.llm_raw_output` (jsonb) for audit and replay.
- **Numbers:** the LLM returns decimal strings, which are converted to `Decimal` without loss. Columns are unconstrained `numeric` with no fixed scale, so nothing is rounded on storage.
- **Strings:** stored byte for byte. Trimming happens only in comparisons (dedupe, evaluation), never on the stored value.
- **Line items:** stored in the order received, so `position` equals the index in the LLM array plus 1. The number of lines is never changed.
- **Derived values live in separate columns.** They never overwrite LLM values:
  - `supplier_name_normalized` is derived from `supplier_name`, for dedupe only.
  - `invoice_date` (DATE) is derived from `invoice_date_iso_candidate`, and is null when that is not a real date. Required by the README (e.g. invoice_07). The LLM's own `invoice_date_iso_candidate` and `invoice_date_as_written` are kept untouched.
  - `status` and `rejection_reasons` come from the validator.
- **Validation reads only.** It never mutates the extracted data.
- **How this fits the brief's rule** ("validates before accepting… a failed invoice is stored as rejected, with the reason"):
  - Validation decides `status`. It does not change the data and does not block storage.
  - The flow is: extract, store the LLM values as received, set `accepted` (no reasons) or `rejected` (with reasons).
  - Both outcomes are stored. This matches README: "For a rejected invoice, the fields hold the values as written."

## LLM retry policy (per invoice)
- The retry loop lives in one place, `extraction/llm_retry_policy.py`. The SDK's built-in retries are off (`max_retries=0`) so every attempt is counted and logged by us.
- `LLM_MAX_ATTEMPTS=3` (the first call plus 2 retries).
- Backoff is exponential with full jitter: base 1s, factor 2, capped at 8s (`LLM_RETRY_BASE_DELAY_SECONDS`, `LLM_RETRY_MAX_DELAY_SECONDS`). A `retry-after` header from the API takes precedence when present.
- The per-attempt timeout is 60s (`LLM_REQUEST_TIMEOUT_SECONDS`).

| Failure | Retry? | Why |
|---|---|---|
| `APIConnectionError`, `APITimeoutError` | yes | transient network |
| `RateLimitError` (429) | yes | wait for `retry-after` |
| `InternalServerError` (5xx), overloaded (529) | yes | transient API side |
| `stop_reason == "max_tokens"` (truncated output) | yes, once, with `max_tokens` doubled | output didn't fit |
| Structured output fails Pydantic parse | yes | rare malformed output |
| `stop_reason == "refusal"` after the server-side fallback | no | same input gives the same refusal |
| `BadRequestError` (400), `AuthenticationError` (401), `PermissionDeniedError` (403), `NotFoundError` (404) | no, fail fast | config or input error; retrying wastes calls |

- **Every attempt** (success or failure) is written to `extraction_attempts` in its own short transaction: `id`, `request_id`, `invoice_id` (set in the same transaction that inserts the new invoice; stays null for failed or duplicate requests), `attempt_number`, `outcome` (`success|retryable_error|fatal_error`), `error_type`, `error_message`, `input_tokens`, `output_tokens`, `cost_usd`, `duration_ms`, `created_at`.
- **When all attempts fail:** return `503` with a `Retry-After` header and the `request_id`. Nothing is written to `invoices`, so `status` stays strictly `accepted|rejected`.
- **Fatal (non-retryable) errors:** return `502` with the `request_id`. Attempts are logged the same way.
- `cost_usd` on an invoice is the sum over all its attempts, so failed attempts count toward the cost per document.

## Validation (pure Python, deterministic)
- `status` is never null: always `accepted` or `rejected`. It is set only by the validator.
- `accepted` means there are zero rejection reasons. One or more reasons means `rejected`.
- Every check runs, and all failures are collected, not just the first.
- Rejected invoices store the extracted values as written.

### Rejection reasons (closed list, enum `RejectionReasonCode`)
| Code | Triggered when | Message |
|---|---|---|
| `MISSING_SUPPLIER_NAME` | `supplier_name` null or blank | Required field missing: supplier name. |
| `MISSING_INVOICE_NUMBER` | `invoice_number` null or blank | Required field missing: invoice number. |
| `MISSING_INVOICE_DATE` | `invoice_date_as_written` and `invoice_date_iso_candidate` are both null | Required field missing: invoice date. |
| `INVALID_INVOICE_DATE` | at least one of `invoice_date_as_written` / `invoice_date_iso_candidate` is not null, and `invoice_date_iso_candidate` is null or fails `date.fromisoformat` (e.g. 31/02); derived `invoice_date` is null, LLM values kept. *(Amended in M2 with user approval: previously required `invoice_date_as_written` not null, which let an impossible ISO candidate with no written date pass.)* | Invoice date is not a valid date. |
| `MISSING_CURRENCY` | `currency` null | Required field missing: currency. |
| `INVALID_CURRENCY_CODE` | `currency` does not match `^[A-Z]{3}$` | Currency is not a valid ISO 4217 code. |
| `MISSING_TOTAL` | `total` null | Required field missing: total. |
| `MISSING_LINE_ITEM_AMOUNT` | any line item `amount` null (sum can't be computed) | A line item has no amount. |
| `TOTALS_MISMATCH` | `abs(sum(amounts) + tax_amount - total) > 0.01` (missing tax counts as 0); skipped if `MISSING_TOTAL` or `MISSING_LINE_ITEM_AMOUNT` | Line items plus tax do not add up to the stated total. |

- Each reason is stored and returned as `{code, message, detail}`.
- `detail` holds the evidence, e.g. `{"line_items_sum": "3860.00", "tax_amount": "579.00", "computed_total": "4439.00", "stated_total": "4539.00"}`.
- Expected on the samples: 04 → `TOTALS_MISMATCH`, 07 → `INVALID_INVOICE_DATE`, 09 → `MISSING_INVOICE_NUMBER`.

## Duplicate prevention
- Uniqueness key: (`supplier_name_normalized`, `invoice_number`).
- Normalization: trim, lowercase, collapse whitespace.
- Enforced in the DB: a partial unique index `WHERE invoice_number IS NOT NULL AND supplier_name_normalized IS NOT NULL`. This also covers concurrent requests.
- Any existing row blocks a new one, whether accepted or rejected. A corrected resend needs a new number.
- On duplicate: nothing new is stored. Returns `200` with the existing invoice (a new invoice returns `201`).
- Insert uses `ON CONFLICT DO NOTHING`, then fetches the existing row.
- No invoice number (e.g. invoice_09): the duplicate check is skipped and the invoice is stored as rejected.
- Known cost: the number is only known after extraction, so the LLM is still called for a duplicate. Future fix: a raw-text hash pre-check.

## API
| Method | Path | Behaviour |
|---|---|---|
| POST | `/v1/invoices` | Body `{invoice_text, source_filename?}`. Extract, validate, deduplicate, store. Returns `201` (new) or `200` (existing duplicate) with the full result, including `status`, `rejection_reasons`, usage and `cost_usd`. |
| GET | `/v1/invoices/{invoice_id}` | Return the stored result. |
| GET | `/health` | Liveness plus DB check. |

- **Response body.** Field names match `expected.json` so the evaluator compares them 1:1:
  ```json
  {"invoice_id": "uuid", "status": "accepted|rejected",
   "rejection_reasons": [{"code": "...", "message": "...", "detail": {}}],
   "supplier_name": "...", "invoice_number": "...", "invoice_date": "YYYY-MM-DD|null",
   "invoice_date_as_written": "...", "currency": "SAR", "total": "1842.30", "tax_amount": "240.30",
   "line_items": [{"position": 1, "description": "...", "quantity": "12", "unit_price": "89.00", "amount": "1068.00"}],
   "llm_model": "...", "prompt_version": "...", "input_tokens": 0, "output_tokens": 0, "cost_usd": "0.008000",
   "created_at": "..."}
  ```
- Decimals are serialized as JSON strings exactly as stored, so precision is never lost to float. `invoice_date` is the derived DATE.
- A rejected invoice is a valid business outcome, so it returns `201`, not `4xx`.
- LLM failures return `503` (retries exhausted) or `502` (fatal). See the retry policy above.

## Persistence
- `invoices`: `id` (uuid), `source_filename`, `raw_text`, `status` (enum `accepted|rejected`, NOT NULL), `rejection_reasons` (jsonb, NOT NULL, `[]` when accepted), `supplier_name`, `supplier_name_normalized` (derived), `invoice_number`, `invoice_date` (derived DATE), `invoice_date_as_written`, `invoice_date_iso_candidate`, `currency`, `total`, `tax_amount` (unconstrained `numeric`), `llm_raw_output` (jsonb), `llm_model`, `prompt_version`, `input_tokens`, `output_tokens`, `cost_usd` (numeric(10,6)), `created_at`.
- `invoice_line_items`: `id` (uuid), `invoice_id`, `position`, `description`, `quantity`, `unit_price`, `amount` (unconstrained `numeric`, no rounding). All values are nullable and stored exactly as the LLM returned them.

### Invoice ↔ line items relation
```
invoices 1 ──── 0..N invoice_line_items
   id  ◄──────── invoice_id (FK, NOT NULL, ON DELETE CASCADE)
```
- **Type:** one-to-many composition. A line item exists only inside its invoice and is never shared or reused.
- **Database rules:**
  - `invoice_id` is NOT NULL, with an FK to `invoices.id` and `ON DELETE CASCADE`.
  - `position` is 1-based and keeps the order printed on the invoice. Unique on (`invoice_id`, `position`).
  - Indexed on `invoice_id`.
- **Zero lines are allowed.** That invoice is stored, and validation rejects it with `TOTALS_MISMATCH` unless `tax_amount == total`.
- **Atomic write:** the invoice and all its lines are inserted in one transaction. Either everything is stored or nothing is.
- **Immutable:** lines are never updated or deleted on their own. Since duplicates are blocked, an invoice is never rewritten.
- **SQLAlchemy:**
  - `InvoiceTable.line_items = relationship(back_populates="invoice", cascade="all, delete-orphan", order_by=position, lazy="selectin")`.
  - `InvoiceLineItemTable.invoice = relationship(back_populates="line_items")`.
- **Domain/API:** `Invoice.line_items: list[LineItem]`, always ordered by `position`. A line never appears in the API without its invoice.
- **Discounts:** stored as a normal line with a negative `amount` (and `unit_price`), as in invoice_05.
- **Not validated per line:** `quantity × unit_price == amount` is not checked. The brief only requires the sum check. This is listed as a future rule.

### Other
- `extraction_attempts`: one row per LLM call (see retry policy).
- Alembic migrations run in the one-shot `migrate` service (see Idempotent startup).
- Tests use a separate database, `invoice_intake_test`, on the same `db` service (`TEST_DATABASE_URL`). Each test runs in a transaction that is rolled back. Run them with `docker compose run --rm test`.

## Idempotent startup (starting containers twice creates no duplicates)
| Scenario | What prevents duplicates |
|---|---|
| `docker compose up` run twice, or a restart | Data lives in the named volume `postgres_data` and survives. Startup inserts **no data**: no seeding, and the samples are never loaded automatically. |
| Migrations on every start | A one-shot `migrate` service runs `alembic upgrade head`. Alembic records the applied version in `alembic_version`, so a second run does nothing. |
| Several API replicas starting at once | `api` waits for `migrate` (`depends_on: condition: service_completed_successfully`). `migrations/env.py` also takes a Postgres advisory lock (`pg_advisory_lock`), so only one migration runs at a time. |
| Postgres container restarted | `POSTGRES_*` init only runs on an empty volume, so existing data is untouched. |
| Evaluator run twice | Each sample is deduplicated on (supplier, number) and returns `200` with the existing invoice. No new rows. |
| Same invoice POSTed concurrently (two replicas) | The partial unique index plus `INSERT … ON CONFLICT DO NOTHING RETURNING id` means only one insert wins. The loser fetches the existing row. |
| Lines of a duplicate | Lines are inserted only when the invoice insert returned a new `id`, in the same transaction. A conflict inserts zero lines. |
| Cost of a duplicate request | Its `extraction_attempts` rows are kept, linked by `request_id`, with `invoice_id` null. The existing invoice's `cost_usd` is never modified. |
| `docker compose down -v` | Deletes the volume on purpose, so it is a fresh, empty DB. This is the only way to reset. |

- **Compose service order:** `db` (healthcheck `pg_isready`), then `migrate` (one-shot), then `api` (healthcheck `/health`), then `evaluator` (manual run, depends on `api` being healthy).

## Evaluation command
- `docker compose run --rm evaluator` runs `python -m evaluation.run_sample_evaluation`.
- It POSTs each `samples_v0.1/invoices/*.txt` to the running API, so it tests the real path including the DB.
- It compares the results with `expected.json` per field: `supplier_name`, `invoice_number`, `invoice_date`, `currency`, `total`, `tax_amount`, `line_items` (all lines equal, in order), `status`.
- Strings are compared trimmed and exact. Numbers are compared as `Decimal` at 2 places. `rejection_reason` is not scored (its wording may differ).
- `expected.json` is loaded with `json.load(..., parse_float=Decimal)` so float artifacts never cause false mismatches. `null` matches only `null`.
- The samples are mounted read-only into the evaluator container (`./samples_v0.1:/samples:ro`). The API URL comes from `INTAKE_API_BASE_URL`.
- It also prints rejection codes next to expected reasons for a manual cause check.
- On a re-run, duplicates return the stored result (`200`). For a fresh extraction, reset the DB with `docker compose down -v`.
- It prints a per-invoice mismatch table, accuracy per field (x/10, %), average and total cost per document, and average latency.

## Configuration (env vars; `.env.example` with placeholders only, `.env` git-ignored)
`ANTHROPIC_API_KEY`, `DATABASE_URL`, `POSTGRES_PASSWORD`, `LLM_MODEL=claude-sonnet-5-5`, `LLM_EFFORT=low`, `LLM_MAX_ATTEMPTS=3`, `LLM_RETRY_BASE_DELAY_SECONDS=1`, `LLM_RETRY_MAX_DELAY_SECONDS=8`, `LLM_REQUEST_TIMEOUT_SECONDS=60`, `LLM_INPUT_PRICE_PER_MILLION_USD=2.00`, `LLM_OUTPUT_PRICE_PER_MILLION_USD=10.00`, `TEST_DATABASE_URL`, `INTAKE_API_BASE_URL`, `MAX_INVOICE_TEXT_BYTES=51200`.
- Compose uses `${VAR:?}` so a missing secret fails fast.

## ORM: SQLAlchemy 2.0 + Alembic
- **Why SQLAlchemy 2.0:** the Python standard for PostgreSQL. It has typed models (`Mapped[...]` / `mapped_column`), native `Numeric` to `Decimal`, `JSONB`, partial unique indexes, and `ON CONFLICT` through `postgresql.insert`.
- **Why Alembic:** versioned, reviewable schema migrations. It is required once the schema evolves.
- **Not SQLModel:** it merges API schemas with DB tables. We keep them separate so the API contract and the storage can change independently.
- **Not Django ORM:** it brings a whole framework we don't need.
- **Not raw SQL:** no migrations, and more boilerplate.
- **Sync engine + `psycopg` 3:** enough for a synchronous MVP. Moving to the async engine later is a contained change inside `persistence/`.
- **Rule:** ORM models never leave `persistence/`. The repository converts them to and from domain models.

## Project structure (src layout, one responsibility per folder)
```
pyproject.toml                  # dependencies, pytest + ruff config
Dockerfile
docker-compose.yml              # services: db, migrate, api, evaluator, test; volume postgres_data
NOTES.md                        # agent mistakes + corrections log (deliverable input)
.env.example                    # placeholder names only, no values
alembic.ini
README.md                       # how to run, test, evaluate

src/invoice_intake_service/
  main.py                       # builds the FastAPI app, wires dependencies
  settings.py                   # all env vars in one typed Settings class

  domain/                       # pure business types, imports nothing from this project
    invoice.py                  # ExtractedInvoice, ValidatedInvoice, LineItem, InvoiceStatus
    rejection_reasons.py        # RejectionReasonCode enum + messages, RejectionReason

  extraction/                   # text -> ExtractedInvoice
    invoice_extractor.py        # InvoiceExtractor protocol (the swap point)
    claude_invoice_extractor.py # Anthropic call, usage + cost
    extraction_prompt.py        # system prompt text + PROMPT_VERSION constant
    llm_retry_policy.py         # retryable-error rules + backoff loop

  validation/                   # ExtractedInvoice -> ValidatedInvoice (no I/O)
    invoice_validator.py        # one small function per rule, validate_invoice() runs all

  persistence/                  # the only place that knows about the database
    database_session.py         # engine + session factory
    database_tables.py          # SQLAlchemy ORM models
    invoice_repository.py       # save_invoice_if_new(), find_invoice_by_id()

  services/
    invoice_intake_service.py   # process_invoice_text(): extract -> validate -> dedupe -> store

  api/
    invoice_routes.py           # HTTP endpoints only, no business logic
    api_schemas.py              # request/response models (public contract)

migrations/versions/            # Alembic migration files

evaluation/
  run_sample_evaluation.py      # entry point for the eval command
  field_comparison.py           # per-field comparison rules
  accuracy_report.py            # prints the accuracy and cost tables

tests/                          # mirrors src/ folder names
  validation/test_invoice_validator.py
  services/test_invoice_intake_service.py  # uses FakeInvoiceExtractor
  persistence/test_invoice_repository.py   # duplicate rules, line order, cascade, atomic write,
                                           # round-trip: stored values == LLM output (no rounding/trim)
  evaluation/test_field_comparison.py
```

**Readability rules**
- Dependencies point one way only: `api -> services -> extraction | validation | persistence -> domain`. `domain` imports nothing from the project.
- File and folder names say what they do. No `utils.py`, `helpers.py` or `common.py`.
- One public entry function per module. The name is a verb phrase (`validate_invoice`, `extract_invoice_fields`, `save_invoice_if_new`).
- Type hints everywhere. Docstrings only where the *why* isn't obvious.
- Money is always `Decimal`, never `float`.
- `ruff` handles format and lint.

## Scalability hooks (designed in, not built)
- The `InvoiceExtractor` protocol allows adding providers, model routing or batch extraction.
- The stateless API scales horizontally behind a load balancer.
- The service layer is transport-agnostic, so a queue worker can reuse it later.
- Token usage and cost are stored per invoice for cost monitoring.

## Out of scope
Auth, PDF/OCR input, async queue, circuit breaker across invoices, UI.

## Verification
1. `pytest`: retry policy with a fake client (retries on 429/5xx/timeout up to `LLM_MAX_ATTEMPTS`, no retry on 400/401, honours `retry-after`, 503 after exhaustion, every attempt logged); one test per rejection code; status never null; duplicate POST returns `200` with the same id and no new row; invoices without a number are never deduplicated; comparison logic; service with a fake extractor (no API calls).
2. `docker compose up`, then `curl /health`, then POST `invoice_01.txt` and check for `accepted`.
3. Restart test: run `docker compose up -d`, then `down` (no `-v`), then `up -d` again, then the evaluator twice. Row counts in `invoices` and `invoice_line_items` must be the same after both runs.
4. `docker compose run --rm evaluator`: target 100% on `status` and at least 90% on every other field. Note the cost per document.
5. `grep` the repo for key patterns to confirm no secrets are committed.

## Deliverables (per brief)
- Repo link.
- This spec, at `docs/SPEC.md`.
- Agent session history.
- A half-page note: what the agent got wrong, what was corrected, what to do with two more days.
- The PR history (one PR per milestone) shows the review trail.
