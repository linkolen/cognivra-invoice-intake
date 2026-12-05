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
