# Delivery note

**Result.** All eight milestones were delivered as one PR each. There are 208 tests, none of
which calls the LLM. On the 10 samples, every field scored 100%, at $0.0073 per document and a
p95 latency of 2.7 s. The whole final real run (33 calls) cost $0.24.

**What the agent got wrong, and what was corrected**
- **It added things nobody asked for.** It put a schema constraint, a column default and null
  defaults on read into the M3 code. All three were removed before committing: the spec is the
  contract.
- **It trusted the SDK without checking it.** The plan relied on `messages.parse()`, which drops
  `stop_reason` and `usage` when a reply is truncated. A mock transport showed this before any
  real call. With approval, the extractor switched to `create` plus its own parsing, and the spec
  was amended.
- **Its tests caught its own bugs.** Alembic switched off the app's loggers, and tracebacks could
  quote invoice text. Both were caught by tests written alongside the code, before merge.
- **It made small mistakes in the files it edited.** A YAML anchor matched the wrong place, a
  test assumed fixed column spacing, and evaluation code had an import cycle. All were fixed and
  logged in `NOTES.md`.
- **It found gaps in the spec and asked instead of guessing.** The date rule had a hole and the
  table count was ambiguous.
- **It wrote a self-contradicting check into the spec and didn't notice until the end.**
  Verification step 3 says row counts must stay the same after running the evaluator twice. The
  same spec says invoices without a number are never deduplicated, and `invoice_09` has no
  number. So it adds a row on every run. A two-minute check of the samples against the dedupe rule
  would have caught it at spec time; instead it surfaced in the final real run. Kept as is: no
  number means no dedupe.

**With two more days**
1. Add a lock file (`uv` or `pip-tools`). An unpinned transitive dependency already brought a new
   deprecation warning into a rebuild.
2. Grow the evaluation set beyond 10 samples (layouts, languages, OCR noise). Run the evaluator
   in CI with thresholds as a gate, and add a cost-regression check.
3. Decide on a dedupe key for invoices without a number (a content hash, say), and trim invoice
   numbers in the unique index.
4. Run a few documents through `LLM_EFFORT` and model choices to trade accuracy against cost.
   Add a cross-request circuit breaker and a queue worker that reuses the service layer.
