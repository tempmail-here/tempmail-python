import asyncio, json, re, unittest, os
from pathlib import Path
from unittest.mock import patch
import httpx
from tempmail_here import ApiError, Client

cases = json.loads(Path("fixtures.json").read_text())


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.client = Client("synthetic")
        self.addAsyncCleanup(self.client.aclose)
        self.addCleanup(patch.stopall)
        self.handler = lambda r: httpx.Response(
            503, json={"error": "service_unavailable"}
        )

        async def send(r):
            self.calls.append(r)
            return self.handler(r)

        patch.object(
            self.client._http,
            "_transport_for_url",
            return_value=httpx.MockTransport(send),
        ).start()

    async def test_contract(self):
        for name, c in cases.items():

            def reply(r):
                self.assertEqual(str(r.url), "https://tempmail.here/api/v1" + c["path"])
                self.assertEqual(r.method, c["method"])
                self.assertEqual(r.headers["authorization"], "Bearer synthetic")
                if "body" in c:
                    self.assertEqual(json.loads(r.content), c["body"])
                return httpx.Response(
                    c["status"],
                    headers={"content-type": c.get("type", "")},
                    content=expected
                    if isinstance(expected, bytes)
                    else json.dumps(expected).encode()
                    if expected
                    else b"",
                )

            self.handler = reply
            expected = c["response"]
            if isinstance(expected, str):
                expected = expected.encode()
            args = [
                int(x) if x == "0" else x for x in re.findall(r"/([0-9]+)", c["path"])
            ]
            result = await getattr(
                self.client, re.sub("[A-Z]", lambda m: "_" + m[0].lower(), name)
            )(*args)
            if hasattr(result, "model_dump"):
                result = result.model_dump(mode="json", by_alias=True)
            self.assertEqual(result, expected)

    async def test_errors_stop(self):
        for status, code in [
            (401, "invalid_key"),
            (403, "insufficient_scope"),
            (404, "inbox_not_found"),
            (429, "quota_exhausted"),
            (429, "rate_limited"),
            (503, "service_unavailable"),
        ]:
            self.handler = lambda r: httpx.Response(
                status, json={"error": code}, headers={"Retry-After": "42"}
            )
            with self.assertRaises(ApiError) as ctx:
                await self.client.create_inbox()
            self.assertEqual(
                (ctx.exception.status, ctx.exception.code, ctx.exception.retry_after),
                (status, code, 42),
            )
            self.assertNotIn("synthetic", str(ctx.exception))
        with self.assertRaises(ApiError):
            await self.client.delete_inbox("12")
        self.assertEqual(len(self.calls), 7)

    async def test_poll(self):
        self.handler = lambda r: httpx.Response(
            200, json={**cases["listMessages"]["response"], "items": [], "next": None}
        )
        await self.client.list_messages("12", before="34")
        self.assertEqual(self.calls[-1].url.query, b"before=34")
        with self.assertRaisesRegex(ApiError, "timeout"):
            await self.client.wait_for_message("12", interval=0.001, max_attempts=2)
        self.assertEqual(len(self.calls), 3)
        task = asyncio.create_task(self.client.wait_for_message("12"))
        await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.handler = lambda r: httpx.Response(
            200, json=cases["listMessages"]["response"]
        )
        self.assertEqual(
            (await self.client.wait_for_message("12", after_id="33")).id, "34"
        )
        with self.assertRaisesRegex(ApiError, "timeout"):
            await self.client.wait_for_message("12", after_id="34", timeout=0.01)

    async def test_invalid(self):
        for bad in ["0", "../", "18446744073709551616"]:
            with self.assertRaises(ValueError):
                await self.client.get_inbox(bad)
        self.handler = lambda r: httpx.Response(200, json={"text": "private"})
        with self.assertRaisesRegex(ApiError, "^invalid_response$"):
            await self.client.usage()

    async def test_local_http(self):
        async def handle(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
                data = json.dumps(cases["usage"]["response"]).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
                    + data
                )
                await writer.drain()
            finally:
                writer.close()

        async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
            async with Client("synthetic") as c:
                c._http.base_url = (
                    f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/v1/"
                )
                self.assertEqual((await c.usage()).usage.remaining, 199)

    async def test_timeout(self):
        async def slow(*args, **kwargs):
            await asyncio.sleep(10)

        self.client._timeout = 0.01
        with patch.object(self.client._http, "request", slow):
            with self.assertRaisesRegex(ApiError, "timeout"):
                await self.client.usage()

    async def test_examples(self):
        from examples import usage, inbox

        queue = iter(["usage", "listMessages", "getMessage", "downloadRaw"])

        def respond(request):
            case = cases[next(queue)]
            if case["type"] == "application/json":
                return httpx.Response(200, json=case["response"])
            return httpx.Response(
                200, content=case["response"], headers={"Content-Type": case["type"]}
            )

        self.handler = respond
        with patch.object(usage, "Client", return_value=Client("synthetic")) as factory:
            with patch.object(
                factory.return_value._http,
                "_transport_for_url",
                return_value=httpx.MockTransport(respond),
            ):
                await usage.main()
        self.assertEqual(
            await inbox.read_first(self.client, "12"),
            cases["downloadRaw"]["response"].encode(),
        )

    async def test_redaction(self):
        self.handler = lambda r: httpx.Response(500, json={"error": "private_body"})
        with self.assertRaisesRegex(ApiError, "^http_error$"):
            await self.client.usage()
        self.handler = lambda r: httpx.Response(
            200, json={**cases["getMessage"]["response"], "text": "private_body"}
        )
        self.assertNotIn(
            "private_body", repr(await self.client.get_message("12", "34"))
        )
