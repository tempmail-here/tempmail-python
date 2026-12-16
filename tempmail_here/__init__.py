"""Asynchronous client for TempMail.here v1."""

import asyncio
import math
import os
import re
from types import TracebackType
from typing import Generic, Literal, Self, TypeVar
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)


_API_CODES = {
    "invalid_request",
    "invalid_cursor",
    "invalid_domain",
    "invalid_username",
    "invalid_key",
    "premium_required",
    "insufficient_scope",
    "not_found",
    "inbox_not_found",
    "message_not_found",
    "attachment_not_found",
    "download_unavailable",
    "method_not_allowed",
    "address_unavailable",
    "mailbox_limit",
    "rate_limited",
    "quota_exhausted",
    "premium_custom_limit",
    "service_unavailable",
    "domains_unavailable",
    "storage_unavailable",
}


class Model(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, strict=True, hide_input_in_errors=True
    )


class Receipt(Model):
    request_id: UUID


class Limits(Model):
    included: int
    cap: int | None
    limit: int
    used: int
    remaining: int
    reset_at: str
    per_minute: int


class Usage(Receipt):
    usage: Limits


class Domains(Receipt):
    domains: list[str]


class Inbox(Model):
    id: str
    address: str = Field(repr=False)
    expires_at: str
    short: bool


class InboxResponse(Inbox, Receipt):
    pass


class Page(Receipt, Generic[T]):
    items: list[T]
    next: str | None


class Mail(Model):
    id: str
    sender: str | None = Field(repr=False)
    subject: str | None = Field(repr=False)
    received_at: str
    raw_size: int | None


class Summary(Mail):
    has_attachments: Literal[0, 1] | None


class Attachment(Model):
    id: int
    filename: str = Field(repr=False)


class Message(Mail, Receipt):
    text: str | None = Field(repr=False)
    attachments: list[Attachment]


class ApiError(Exception):
    def __init__(
        self,
        code: str,
        status: int = 0,
        retry_after: int | None = None,
        request_id: str | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.request_id = request_id


def _id(value: str) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch("[1-9][0-9]{0,19}", value)
        or int(value) > 18446744073709551615
    ):
        raise ValueError("Invalid ID")
    return value


def _cursor(before: str | None) -> str:
    return "" if before is None else "?before=" + _id(before)


def _messages(box: str) -> str:
    return f"/inboxes/{_id(box)}/messages"


def _message(box: str, msg: str) -> str:
    return _messages(box) + "/" + _id(msg)


def _duration(value: float) -> float:
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Expected positive finite seconds")
    return value


def _error(r: httpx.Response) -> ApiError:
    try:
        body = r.json()
    except ValueError:
        body = None
    code = body.get("error") if isinstance(body, dict) else None
    retry = r.headers.get("retry-after", "")
    rid = r.headers.get("x-request-id", "")
    return ApiError(
        code if isinstance(code, str) and code in _API_CODES else "http_error",
        r.status_code,
        int(retry) if re.fullmatch("[0-9]{1,10}", retry) else None,
        rid if re.fullmatch("[0-9a-fA-F-]{36}", rid) else None,
    )


class Client:
    def __init__(self, key: str | None = None, *, timeout: float = 10):
        key = os.getenv("TEMPMAIL_KEY") if key is None else key
        if not key or not re.fullmatch("[a-zA-Z0-9_-]+", key):
            raise ValueError("Missing or invalid API key")
        self._timeout = _duration(timeout)
        self._http = httpx.AsyncClient(
            base_url="https://tempmail.here/api/v1/",
            headers={"Authorization": "Bearer " + key},
            timeout=timeout,
            follow_redirects=False,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(
        self,
        path: str,
        method: str = "GET",
        body: dict[str, str] | None = None,
        mime: str = "application/json",
    ) -> bytes:
        try:
            async with asyncio.timeout(self._timeout):
                r = await self._http.request(method, path, json=body)
        except (TimeoutError, httpx.TimeoutException):
            raise ApiError("timeout") from None
        except httpx.HTTPError:
            raise ApiError("network_error") from None
        if not r.is_success:
            raise _error(r)
        expected = {"POST": 201, "DELETE": 204}.get(method, 200)
        if r.status_code != expected or (
            expected != 204 and r.headers.get("content-type", "").split(";")[0] != mime
        ):
            raise ApiError("invalid_response", r.status_code)
        return r.content

    async def _read(
        self, path: str, model: type[M], body: dict[str, str] | None = None
    ) -> M:
        data = await self._request(path, "POST" if body is not None else "GET", body)
        try:
            return model.model_validate_json(data)
        except ValidationError:
            raise ApiError("invalid_response") from None

    async def usage(self) -> Usage:
        return await self._read("/usage", Usage)

    async def domains(self) -> Domains:
        return await self._read("/domains", Domains)

    async def list_inboxes(self, *, before: str | None = None) -> Page[Inbox]:
        return await self._read("/inboxes" + _cursor(before), Page[Inbox])

    async def create_inbox(
        self, *, username: str | None = None, domain: str | None = None
    ) -> InboxResponse:
        return await self._read(
            "/inboxes",
            InboxResponse,
            {
                k: v
                for k, v in {"domain": domain, "username": username}.items()
                if v is not None
            },
        )

    async def get_inbox(self, box: str) -> InboxResponse:
        return await self._read("/inboxes/" + _id(box), InboxResponse)

    async def delete_inbox(self, box: str) -> None:
        await self._request("/inboxes/" + _id(box), "DELETE")

    async def list_messages(
        self, box: str, *, before: str | None = None
    ) -> Page[Summary]:
        return await self._read(_messages(box) + _cursor(before), Page[Summary])

    async def get_message(self, box: str, msg: str) -> Message:
        return await self._read(_message(box, msg), Message)

    async def delete_message(self, box: str, msg: str) -> None:
        await self._request(_message(box, msg), "DELETE")

    async def download_raw(self, box: str, msg: str) -> bytes:
        return await self._request(_message(box, msg) + "/raw", mime="message/rfc822")

    async def download_attachment(self, box: str, msg: str, index: int) -> bytes:
        if type(index) is not int or not 0 <= index <= 9999999:
            raise ValueError("Invalid attachment index")
        return await self._request(
            _message(box, msg) + f"/attachments/{index}",
            mime="application/octet-stream",
        )

    async def wait_for_message(
        self,
        box: str,
        *,
        after_id: str | None = None,
        interval: float = 10,
        timeout: float = 60,
        max_attempts: int = 6,
    ) -> Summary:
        _duration(interval)
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("Invalid attempt count")
        after = int(_id(after_id)) if after_id is not None else 0
        try:
            async with asyncio.timeout(_duration(timeout)):
                for attempt in range(max_attempts):
                    if attempt:
                        await asyncio.sleep(interval)
                    for item in (await self.list_messages(box)).items:
                        if int(_id(item.id)) > after:
                            return item
        except TimeoutError:
            pass
        raise ApiError("timeout")
