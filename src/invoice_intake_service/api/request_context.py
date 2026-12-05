"""Request ID handling: one id per request, echoed in the `X-Request-ID` response header.

A client-supplied `X-Request-ID` is reused when it is a UUID (it is stored in a uuid column with
every LLM attempt); anything else is replaced by a new UUID.
"""

import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

REQUEST_ID_HEADER = "X-Request-ID"


def read_request_id(request: Request) -> uuid.UUID:
    return request.state.request_id


def _request_id_from_header(header_value: str | None) -> uuid.UUID:
    if header_value:
        try:
            return uuid.UUID(header_value.strip())
        except ValueError:
            pass
    return uuid.uuid4()


async def assign_request_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request.state.request_id = _request_id_from_header(request.headers.get(REQUEST_ID_HEADER))
    response = await call_next(request)
    response.headers[REQUEST_ID_HEADER] = str(request.state.request_id)
    return response
