"""Keep credentials out of validation responses on account endpoints."""

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute


class AccountRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                # A missing field can make Pydantic include the *entire* input,
                # including the first-login password, in the default 422 body.
                errors = [
                    {key: error[key] for key in ("loc", "type", "msg") if key in error}
                    for error in exc.errors()
                ]
                raise HTTPException(422, detail=errors) from None

        return handle
