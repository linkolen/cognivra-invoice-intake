"""Request ID handling: one id per request, echoed in the `X-Request-ID` response header.

A client-supplied `X-Request-ID` is reused when it is a UUID (it is stored in a uuid column with
every LLM attempt); anything else is replaced by a new UUID.
"""

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

REQUEST_ID_HEADER = "X-Request-ID"

logger = logging.getLogger(__name__)


def read_request_id(request: Request) -> uuid.UUID:
    return request.state.request_id


def _request_id_from_header(header_value: str | None) -> uuid.UUID:
    if header_value:
        try:
            return uuid.UUID(header_value.strip())
        except ValueError:
            pass
    return uuid.uuid4()


async def track_request(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Assign the request id, echo it, and write one `request_completed` log line."""
    request.state.request_id = _request_id_from_header(request.headers.get(REQUEST_ID_HEADER))
    started_at = time.perf_counter()
    status_code = 500  # if the app raises, the server error handler answers 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers[REQUEST_ID_HEADER] = str(request.state.request_id)
        return response
    finally:
        logger.info(
            "request_completed",
            extra={
                "request_id": request.state.request_id,
                "method": request.method,
                "path": request.url.path,  # never the body or query string
                "status_code": status_code,
                "duration_ms": int((time.perf_counter() - started_at) * 1000),
            },
        )
