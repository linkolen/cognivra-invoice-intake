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
