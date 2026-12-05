# Notes: agent mistakes, corrections and decisions

Running log kept by the implementing agent. It feeds the half-page delivery note.
Each entry: milestone, what happened, what was corrected or decided.

## M1 — Repo & skeleton

- **SQLAlchemy version.** The resolver picked SQLAlchemy 2.1.x by default. The spec's Stack says
  SQLAlchemy 2.0, so the pin was narrowed to the latest 2.0.x (`2.0.59`).
- **Test HTTP client.** Checked whether FastAPI's `TestClient` needs an extra package (it used to
  need `httpx`). With FastAPI 0.165.1 it works with the pinned set alone, so no dependency was
  added outside the Stack list.
- **Effort values.** `LLM_EFFORT` is typed as the SDK's own literal
  (`low|medium|high|xhigh|max`, from `anthropic.types.OutputConfigParam`) rather than a free string,
  so a typo fails at startup.
- **Compose verification without touching the real volume.** `postgres` only applies
  `POSTGRES_PASSWORD` on an empty volume. Checking `docker compose up` with throwaway values in the
  default project would have initialised the real `postgres_data` volume with a dummy password.
  The check ran under a separate project name (`-p invoice-intake-m1check`) and was removed with
  `down -v` afterwards.
- **Test command in M1.** The workflow says to run tests with `docker compose run --rm test`, but
  the `test` service is only added in M3.2. In M1 the suite runs locally with Python 3.12 from a
  `.venv` (`pytest`); the `test` service takes over from M3.
- **Root `SPEC.md` ignored.** The working copy at the repo root is git-ignored; the committed copy
  is `docs/SPEC.md`, so there is one source of truth in the repo.

## M2 — Validation

- **Currency regex trap.** `re.match(r"^[A-Z]{3}$", "SAR\n")` is true because `$` also matches
  before a trailing newline. The rule uses `re.fullmatch(r"[A-Z]{3}")`; a test covers `"EUR\n"`.
- **`date.fromisoformat` is looser than `YYYY-MM-DD`.** On Python 3.12 it also accepts
  `20261005` and `2026-W41-1`. The spec names `date.fromisoformat`, so the rule uses it as
  written; flagged to the user as an open question rather than tightened silently.
- **Spec gap in the date rules (fixed with user approval).** If `invoice_date_as_written` was null
  but `invoice_date_iso_candidate` was an impossible date, no rule fired (`MISSING_INVOICE_DATE`
  needs both null, `INVALID_INVOICE_DATE` needed `as_written` not null), so the invoice could be
  accepted with a null derived date. First implemented literally and raised with the user; the user
  approved the fix: `INVALID_INVOICE_DATE` now fires when any date was extracted but no real date
  can be derived. `docs/SPEC.md` amended; two tests added.
- **`TOTALS_MISMATCH` detail when tax is missing.** `tax_amount` in `detail` is `null` (what was
  extracted), while the computation uses 0 as the spec says. `computed_total` shows the result.
- **Commit granularity.** M2.1–M2.3 live in one module and were written together, so they landed
  in one `feat:` commit instead of three.
- **Cross-check.** Running the validator on the field values from `expected.json` (07 with its
  as-written date `31/02/2026`) gives the expected status and code for all 10 samples.

## M3 — Persistence

- **Spec ambiguity: "three tables".** M3.1 said three tables, while M7.1 adds `extraction_attempts`
  with its own migration. Asked the user: M3 creates only `invoices` and `invoice_line_items`;
  `extraction_attempts` comes in M7.
- **First draft added schema the spec did not ask for:** a `position >= 1` check constraint and a
  `'[]'` server default on `rejection_reasons`. Removed both before committing (schema changes need
  the user's OK). Kept `created_at DEFAULT now()`, which the spec implies but does not spell out.
- **First draft of the repository filled nulls with defaults on read** (`or ""`, `or 0`). That
  would quietly invent values. Removed: a null in a column the service always writes now fails
  domain validation loudly.
- **Migration written by hand, then checked for drift** with `alembic check` against a migrated DB:
  "No new upgrade operations detected."
- **Atomicity is local to the repository.** `save_invoice_if_new` runs inside a savepoint
  (`begin_nested`), so the invoice and its lines are stored together or not at all, whatever the
  caller's transaction does. The caller still owns the commit.
- **Bare `ON CONFLICT DO NOTHING`** (no conflict target), as the spec writes it. The only other
  unique key is the random UUID primary key.
- **Blank supplier name normalizes to null**, so it never takes part in dedupe (same as a missing
  supplier). Covered by a test.
- **Test DB.** The test fixtures create `invoice_intake_test` if it is missing (works on an
  existing volume, unlike an init script), refuse any database whose name does not end in `_test`,
  and migrate it with the real Alembic migrations. Each test runs in a rolled-back transaction.
- **Compose interpolation trap.** `${TEST_DATABASE_URL:?}` on the `test` service would make plain
  `docker compose up` fail, because compose interpolates every service even in inactive profiles.
  The `test` service uses `:-` plus `REQUIRE_DATABASE_TESTS=1`, so the suite fails (not skips)
  there when the URL is missing. Locally without the URL, database tests are skipped.
- **pytest cache warning in the container.** The non-root test user cannot write `.pytest_cache`;
  the test image disables the cache plugin.
- **`/health` returns 503 when the database is unreachable.** The spec says "liveness plus DB
  check" without a status code for failure; 503 is the conventional choice. Verified live: 200 →
  stop db → 503 → start db → 200 without restarting the API (`pool_pre_ping`).
- **Open question (dedupe key and invoice numbers).** The unique index uses the raw
  `invoice_number`, so `" INV-1"` and `"INV-1"` are not duplicates, and a blank `"  "` number
  (rejected as missing by the validator) still takes part in dedupe. The spec says trimming happens
  in dedupe comparisons. Raised with the user, who chose to keep the spec as written (known
  limitation, listed in the M3 PR).

## Plan change — real LLM calls

- **All real Anthropic calls are deferred to one run at the end of development** (user decision,
  after M3). The user will provide the API key in `.env`. This defers the optional M4 call on
  `invoice_01`, the M5 "done when" manual POST, and the M6 full evaluator run. Until then every
  test uses fakes.

## M4 — Extraction

- **SDK verification changed the design (approved spec change).** In anthropic 2.17.0,
  `beta.messages.parse()` validates the reply inside the SDK. On a truncated reply
  (`stop_reason: max_tokens`) it raises a bare pydantic `ValidationError` and drops `stop_reason`
  and `usage` — proven with a local mock transport. That made two retry-table rows impossible
  (double `max_tokens`; bill failed attempts). With the user's OK the extractor calls
  `beta.messages.create` with the same schema constraint (`output_config.format` from the SDK's
  public `transform_schema`) and validates the reply itself. `docs/SPEC.md` amended.
- **`fallbacks` is beta-only.** It exists only on `client.beta.messages`, with the
  `server-side-fallback-2026-07-01` beta header. Verified the header and body as the SDK sends them.
- **LLM output schema separate from the domain model.** The domain `ExtractedInvoice` uses
  `Decimal`, whose JSON schema lets the model answer with a plain number (float risk). The LLM
  schema uses `string | null` numbers with a decimal pattern; every key is required and extra keys
  are forbidden. The SDK moves `pattern` into the description, so the pattern is enforced by our
  Pydantic validation, and a failure is a retryable malformed reply.
- **Retry table edges not in the spec, decided conservatively:** other 4xx (409, 413, 422) are
  fatal (no wasted calls); a second `max_tokens` truncation is fatal (the table says "once");
  exceptions outside the table (our bugs) propagate unchanged. `retry-after` is used as sent,
  without the 8 s cap, because the spec says it takes precedence.
- **Tokens on the invoice are summed over all attempts**, like `cost_usd`, so cost always equals
  tokens × prices. Cached input tokens are billed at the full input price (upper bound).
- **`llm_raw_output` stores the whole API message** (`response.to_dict()`): id, model,
  stop_reason, usage, and the model's JSON text byte for byte. More faithful than re-serialising
  the parsed object.
- **`llm_model` is the model that answered** (`response.model`), which differs from the setting
  if the server-side fallback ran.
- **`INITIAL_MAX_OUTPUT_TOKENS = 4096`** (constant, not an env var: the spec's config list has no
  such variable). Unused tokens are not billed; truncation doubles it once.
- **Prompt hardening:** `<invoice_text>` tags inside the invoice text are neutralised so the text
  cannot close the data block early. A test checks the prompt contains no supplier name, invoice
  number, line description or amount from `expected.json`.
- **Error messages never carry invoice content.** Validation errors are reported as field paths
  and error types only (tested).
- **No real LLM call made.** The optional M4 call on `invoice_01` is deferred to the final run.

## M5 — Service & API

- **`Retry-After` always has a value.** When every attempt fails and the API sent no
  `retry-after`, the 503 needs one anyway. The retry policy now falls back to
  `LLM_RETRY_MAX_DELAY_SECONDS`; the route rounds up to whole seconds (`3.2` → `4`). Small change
  to M4 code, with its own test.
- **FastAPI return-type trap.** Annotating the POST route as `InvoiceResponse | JSONResponse`
  made FastAPI fail at import ("Invalid args for response field"). Fixed by setting
  `response_model=InvoiceResponse` explicitly; error paths return a `JSONResponse`, which bypasses
  it.
- **Error body before M7.** 502/503 return `{"detail", "request_id"}` as plain JSON. The spec's
  RFC 7807 handler and `X-Request-ID` header are M7.2, so they were not pulled forward.
- **`request_id` is generated per POST** and passed to `process_invoice_text`. It is used for
  attempt logging from M7.
- **GET of an unknown id returns 404**, and a malformed id 422 (FastAPI validation). The spec does
  not state these; they are the conventional codes.
- **Response follows the spec's shape exactly.** It does not include `invoice_date_iso_candidate`
  or `source_filename` (both stored, not in the documented response). `position` is computed from
  the stored order. A test checks every field `expected.json` scores is present.
- **Test isolation with a committing service.** The service commits its own transaction, so the
  fixtures now bind a session factory to the rolled-back test connection
  (`join_transaction_mode="create_savepoint"`). Verified the test database has 0 invoices after
  the run.
- **No live POST in the smoke test.** With a dummy key the container would still send the invoice
  to Anthropic. The live check covered `/health`, GET 404 and the OpenAPI contract instead.
- **Deferred to the final real run:** M5 "done when" manual POST of `invoice_01` → 201 `accepted`.

## M6 — Evaluator

- **No new dependency for HTTP.** The evaluator POSTs with stdlib `urllib`; its HTTP code is
  tested against a local `http.server` (201, 503, unreachable), never the real API.
- **Evaluator reads env directly**, not the service `Settings`: it needs neither the API key nor
  the database URL, which `Settings` requires. `INTAKE_API_BASE_URL` is required (exit 2 if
  missing); `SAMPLES_DIRECTORY` defaults to `/samples` (the read-only mount).
- **A failed request scores zero on every field.** Comparing an empty body would have "matched"
  fields whose expected value is null (e.g. invoice_09's `invoice_number`). Tested.
- **Float guard.** Comparing a float raises with a message naming `parse_float=Decimal`, so a
  wrongly loaded `expected.json` fails loudly instead of giving false mismatches.
- **Report extras within scope:** NFR targets next to the measured values (status 100 %, other
  fields ≥ 90 %, cost ≤ $0.02, p95 ≤ 10 s), and p95/max latency next to the average. The command
  still exits 0 after printing; it is not a CI gate yet (spec's evolution path).
- **Import cycle.** `accuracy_report` needed the runner's result types and the runner needed the
  report. Fixed with a type-only import instead of a function-level import.
- **Two of my test mistakes:** a table row asserted with fixed spacing (column widths depend on
  the longest field name), and counting `"10/10"` in the report (it also appears in
  "Documents with a result: 10/10"). Tests now parse the accuracy table.
- **Compose edit mistake:** inserting the `evaluator` block before `"  test:\n"` matched the end
  of a healthcheck's `      test:` line and broke the YAML. Restored from git and inserted at an
  exact anchor; `docker compose config` verified.
- **Ruff first-party detection.** The top-level `evaluation` package was sorted as third-party.
  `src = ["src", "."]` fixes it.
- **Local permission trap (this working copy only).** `samples_v0.1/` and `invoices/` here are
  `drwx------`. Git stores only file modes, so a fresh clone gets normal `755` directories. But in
  this folder the container's non-root user cannot read them:
  - test image: fixed with `COPY --chown=appuser:appuser`;
  - evaluator bind mount: cannot be fixed in the image. Run it here with
    `docker compose run --rm --user "$(id -u)" evaluator`, or the user can `chmod 755` the two
    directories (no file content changes). `samples_v0.1/` was not modified.
- **Dry run without the LLM.** Evaluator container pointed at a non-existent API: reads the mount,
  attempts all 10 POSTs, prints every report section, failures score 0.
- **Deferred to the final real run:** M6.6 full evaluator run (about $0.08) and the "done when"
  (`status` at 100 %).

## M7 — Hardening

- **Attempts stored as they happen, not at the end.** An `on_attempt` callback runs through the
  retry policy; the service writes each attempt in its own short transaction (the spec's wording),
  so attempts survive even if the request dies mid-retry. `invoice_id` is set in the savepoint
  that inserts a new invoice; failed and duplicate requests keep `invoice_id` null.
- **Schema choices for `extraction_attempts` not spelled out in the spec:** `outcome` is a PG enum
  (`success|retryable_error|fatal_error`); FK `invoice_id → invoices.id` (no cascade); index on
  `request_id` (used by the linking update); token/cost/duration columns NOT NULL. Flagged to the
  user.
- **Attempt types moved to `domain/`** (`ExtractionAttempt`, `AttemptOutcome`): persistence may
  only depend on the domain. `invoice_extractor` re-exports them.
- **Model/migration drift test.** `compare_metadata` against the migrated test DB must be empty;
  catches a model change without a migration.
- **RFC 7807 everywhere.** Routes raise; app-level handlers produce problem+json for 404, 413,
  422, 502, 503 and 500. Validation errors drop FastAPI's `input` field, which would echo the
  invoice text. A 500 never shows internals. The 500 handler sets `X-Request-ID` itself because it
  runs outside the middleware.
- **`X-Request-ID`:** a client value is reused only if it is a UUID (it is stored in a uuid
  column); otherwise a new one is generated.
- **Alembic silenced the app's loggers (real bug, found by a test).** `fileConfig()` defaults to
  `disable_existing_loggers=True`, so migrating in-process (the test fixtures) disabled every
  logger created before. Fixed in `migrations/env.py`.
- **Tracebacks could leak input.** `traceback.format_tb` includes source lines; the first version
  of the "no raw text" test caught it. Exceptions are now logged as type + frame locations only,
  never the message or source.
- **JSON logs from the first line:** uvicorn runs with `--log-config logging_config.json` and
  `--no-access-log` (the app logs one `request_completed` line per request). Verified every line
  the container writes parses as JSON.
- **Advisory lock tested with real processes.** Alembic's `context` is process-global, so the test
  runs separate `alembic upgrade head` processes against a throwaway database. With the previous
  `env.py` mounted over the new one, the two lock tests fail; with the lock they pass.
- **413 is a service rule.** The cap is checked in UTF-8 bytes before any LLM call (`é` counts
  twice). Verified live: a 60 KB POST returns a 413 problem and logs no attempt.
- **Restart check without the LLM** (with migration 0002): second `up` runs no upgrade, data
  survives. The spec's full version (evaluator twice) is deferred to the final real run.

## M8 — Docs & delivery

- **README written for a newcomer:** prerequisites, `.env` table, run, test, evaluate, reset,
  architecture. Every command in it was taken from the setup the milestones verified. It includes
  a `.env` check that prints no values (`docker compose config --quiet`) and the evaluator's
  `--user "$(id -u)"` fallback for hosts where `samples_v0.1/` is not world-readable.
- **Real key found in `.env.example` (not committed).** When the user added the key, it also
  landed in the tracked `.env.example` in the working tree. Detected by `git status` (value checked
  by prefix and length only, never printed). The file was never staged. A note in the README now
  says `.env.example` is committed and must hold placeholders only.
- **New pytest warning after a rebuild:** a `DeprecationWarning` from FastAPI's own telemetry
  import of `opentelemetry._logs`. Transitive dependencies are not locked, so a rebuild picked up
  a newer `opentelemetry`. Not our code; no impact. A lock file is on the two-more-days list.
- **Secret scan (verification step 5):** `git grep` of the committed tree and `git log -p --all`
  for `sk-ant-…`, AWS/GitHub key shapes, private keys and hard-coded passwords: 0 matches. No
  `.env`, PDF, ZIP or root `SPEC.md` is tracked.
- **No real volume existed before the final run** (`docker volume ls`), so no `down -v` was needed.

## Final real run (M4/M5/M6/M7 deferred checks)

Run on the user's key after M8 docs, on the real `invoice-intake` project. 33 LLM calls in total,
**$0.2356** (82,912 input / 6,980 output tokens).

- **Setup slip (user's `.env`, caught before any call):** `DATABASE_URL`/`TEST_DATABASE_URL` still
  held the literal `<POSTGRES_PASSWORD>`, so `migrate` failed authentication. Diagnosed with a
  script that printed only booleans (placeholder present? password matches?), never the values.
- **Verification 2 (M5 "done when"):** `/health` → `{"status":"ok","database":"ok"}`; POST
  `invoice_01` → **201 `accepted`**, $0.007724, 3.8 s. Repeat POST → 200, same `invoice_id`.
- **Verification 4 (M6 "done when"):** evaluator → **100 % on all 8 fields**, `status` 10/10,
  $0.007339 per document (target ≤ $0.02), average 2.24 s, p95 2.66 s (target ≤ 10 s). Rejections:
  04 `TOTALS_MISMATCH`, 07 `INVALID_INVOICE_DATE`, 09 `MISSING_INVOICE_NUMBER`, as expected.
- **Live retry evidence:** one call failed with `APIConnectionError`; attempt 2 succeeded. Both
  attempts are in `extraction_attempts`, linked to the invoice.
- **Logs:** 73 API log lines, all JSON, none containing invoice content.
- **Verification 3 (M7 restart test) — spec contradiction found.** `down` (no `-v`) and `up`: no
  migration ran, all rows survived (10 invoices / 26 lines). The evaluator twice then added
  exactly **one invoice and two lines per run, all `invoice_09`**, which has no invoice number.
  The spec also says "invoices without a number are never deduplicated" (tested in M3), so step
  3's "row counts must be the same" cannot hold for this sample set. Behaviour was not changed;
  raised with the user. Every numbered invoice returned 200 with no new row.
- **Agent mistake, kept as is (user decision).** The contradiction was in the agent's own spec
  and was not caught when step 3 was written: checking the samples against the dedupe rule would
  have shown `invoice_09` cannot be deduplicated. The user chose to keep both the behaviour and
  the spec as written. Recorded under "what the agent got wrong" in `docs/DELIVERY_NOTE.md`.
