FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN useradd --create-home --uid 10001 appuser

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

COPY alembic.ini ./
COPY migrations ./migrations
COPY evaluation ./evaluation
COPY logging_config.json ./

USER appuser

EXPOSE 8000

# JSON logs from the first line; request lines come from the app, so uvicorn's access log is off.
CMD ["uvicorn", "invoice_intake_service.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--log-config", "logging_config.json", "--no-access-log"]


# Test image: runtime plus dev dependencies and the test suite. Used by the `test` service only.
FROM runtime AS test

USER root
RUN pip install ".[dev]"
# The suite runs as a non-root user that cannot write .pytest_cache; it is not needed here.
ENV PYTEST_ADDOPTS="-p no:cacheprovider"
COPY tests ./tests
# Owned by the test user: a local checkout may have owner-only directory modes.
COPY --chown=appuser:appuser samples_v0.1 ./samples_v0.1
USER appuser

CMD ["pytest"]
