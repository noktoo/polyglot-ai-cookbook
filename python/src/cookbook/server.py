"""HTTP contract for UI clients (docs/porting-guide.md, section 5), standard library only.

    GET  /api/recipes
    POST /api/recipes/{id}/run     body: input JSON
    POST /api/recipes/{id}/stream  body: input JSON -> text/event-stream: "delta" {text}*, then "done" {result} or "error"

uv run cookbook-server                  # PORT (default 3000), provider from LLM_PROVIDER as in the CLI
LLM_PROVIDER=mock uv run cookbook-server  # demo mode without keys: every recipe replays its first fixture's mock
API keys stay on the server; the browser never talks to an LLM provider directly.
Optional hardening: API_TOKEN (Bearer token required) and RATE_LIMIT_PER_MINUTE (POSTs per client address).
"""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cookbook.assets import Recipe
from cookbook.blocks import streaming
from cookbook.llm import LlmClient, LlmError, MockClient, create_client
from cookbook.workflows import WORKFLOWS, recipe_path

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
RUN = re.compile(r"^/api/recipes/([\w-]+)/run$")
STREAM = re.compile(r"^/api/recipes/([\w-]+)/stream$")

#: Recipes that can also stream their answer as text deltas.
STREAMS: dict[str, Callable[[LlmClient, dict[str, Any]], Iterator[str]]] = {"bb-08-streaming": streaming.stream}

LlmFactory = Callable[[str], LlmClient]


def demo_mode() -> bool:
    return os.environ.get("LLM_PROVIDER", "").lower() == "mock"


def demo_client(recipe_id: str) -> LlmClient:
    """Demo mode: the recipe's first fixture, replayed."""
    return MockClient(Recipe(recipe_path(recipe_id)).cases()[0]["mock"])


def default_factory(recipe_id: str) -> LlmClient:
    return demo_client(recipe_id) if demo_mode() else create_client()


def api_info() -> dict[str, Any]:
    """GET / and GET /api: what this server is, so a browser opening the port sees more than "not found"."""
    return {
        "service": "polyglot-ai-cookbook",
        "endpoints": ["GET /api/recipes", "POST /api/recipes/{id}/run", "POST /api/recipes/{id}/stream"],
        "demo_mode": demo_mode(),
        "docs": "https://github.com/noktoo/polyglot-ai-cookbook",
    }


def list_recipes() -> list[dict[str, Any]]:
    out = []
    for recipe_id in WORKFLOWS:
        recipe = Recipe(recipe_path(recipe_id))
        heading = (recipe.root / "README.md").read_text("utf-8").split("\n")[0]
        case_input = recipe.cases()[0]["input"]
        # Evals default to their golden set; demo mode shows the fixture input its mock was recorded for
        example = (
            case_input
            if demo_mode()
            else {}
            if recipe_id.startswith("eval-")
            else {k: v for k, v in case_input.items() if k != "today"}
        )
        out.append(
            {"id": recipe_id, "title": re.sub(r"^#\s*", "", heading), "input_example": example, "streams": recipe_id in STREAMS}
        )
    return out


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class BadRequest(Exception):
    pass


class Guard:
    """API_TOKEN and RATE_LIMIT_PER_MINUTE (0 = off): a fixed one-minute window per client address, POSTs only."""

    def __init__(
        self,
        token: str | None = None,
        per_minute: int | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.token = token if token is not None else (os.environ.get("API_TOKEN") or None)
        self.per_minute = per_minute if per_minute is not None else int(os.environ.get("RATE_LIMIT_PER_MINUTE") or 0)
        self.now = now
        self._windows: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def check(self, method: str, authorization: str | None, client: str) -> tuple[int, str, dict[str, str]] | None:
        if self.token and not hmac.compare_digest((authorization or "").encode(), f"Bearer {self.token}".encode()):
            return 401, "unauthorized", {"www-authenticate": "Bearer"}
        if self.per_minute > 0 and method == "POST":
            seconds = self.now()
            minute = int(seconds // 60)
            with self._lock:
                window_minute, count = self._windows.get(client, (minute, 0))
                count = count + 1 if window_minute == minute else 1
                self._windows[client] = (minute, count)
            if count > self.per_minute:
                retry_after = max(1, math.ceil((minute + 1) * 60 - seconds))
                return 429, "rate limit exceeded", {"retry-after": str(retry_after)}
        return None


def make_handler(llm_factory: LlmFactory = default_factory, guard: Guard | None = None) -> type[BaseHTTPRequestHandler]:
    guard = guard or Guard()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            logger.info("%s %s", self.address_string(), format % args)

        def _send(self, status: int, body: Any) -> None:
            payload = _json(body)
            self.send_response(status)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("content-length") or 0)
            if length > MAX_BODY_BYTES:
                self.close_connection = True  # the unread body must not be parsed as the next request
                raise BadRequest("request body too large")
            raw = self.rfile.read(length) if length else b""
            try:
                parsed = json.loads(raw or b"{}")
            except ValueError as e:
                raise BadRequest(f"invalid JSON: {e}") from e
            if not isinstance(parsed, dict):
                raise BadRequest("body must be a JSON object")
            return parsed

        def _denied(self) -> bool:
            assert guard is not None
            denied = guard.check(self.command, self.headers.get("authorization"), self.client_address[0])
            if not denied:
                return False
            status, error, headers = denied
            payload = _json({"error": error})
            self.send_response(status)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(payload)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.close_connection = True  # the request body was not read
            self.end_headers()
            self.wfile.write(payload)
            return True

        def do_GET(self) -> None:
            if self._denied():
                return
            if self.path.split("?")[0] in ("/", "/api"):
                return self._send(200, api_info())
            if self.path.split("?")[0] == "/api/recipes":
                self._send(200, list_recipes())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if self._denied():
                return
            path = self.path.split("?")[0]
            try:
                if m := RUN.match(path):
                    recipe_id = m.group(1)
                    if recipe_id not in WORKFLOWS:
                        self._read_json()
                        return self._send(404, {"error": f"unknown recipe {recipe_id}"})
                    input = self._read_json()
                    return self._send(200, WORKFLOWS[recipe_id](llm_factory(recipe_id), input))
                if m := STREAM.match(path):
                    recipe_id = m.group(1)
                    input = self._read_json()
                    if recipe_id not in STREAMS:
                        return self._send(404, {"error": f"recipe {recipe_id} does not stream"})
                    if not isinstance(input.get("prompt"), str):
                        return self._send(400, {"error": "prompt must be a string"})
                    return self._stream(STREAMS[recipe_id](llm_factory(recipe_id), input))
                self._send(404, {"error": "not found"})
            except BadRequest as e:
                self._send(400, {"error": str(e)})
            except LlmError as e:
                logger.exception("provider error")
                self._send(502, {"error": str(e)})
            except Exception:
                logger.exception("internal error")
                self._send(500, {"error": "internal error"})

        def _stream(self, deltas: Iterator[str]) -> None:
            """Server-Sent Events. An error before the first delta still gets a normal status (raised to do_POST)."""
            iterator = iter(deltas)
            parts: list[str] = []
            try:
                first = next(iterator, None)
            except BaseException:
                close = getattr(iterator, "close", None)
                if close:
                    close()
                raise
            self.send_response(200)
            self.send_header("content-type", "text/event-stream; charset=utf-8")
            self.send_header("cache-control", "no-cache")
            self.send_header("x-accel-buffering", "no")
            self.send_header("connection", "close")  # no content-length: the stream ends when the connection closes
            self.end_headers()
            self.close_connection = True

            def event(name: str, data: Any) -> None:
                self.wfile.write(f"event: {name}\ndata: ".encode() + _json(data) + b"\n\n")
                self.wfile.flush()

            try:
                delta = first
                while delta is not None:
                    parts.append(delta)
                    event("delta", {"text": delta})
                    delta = next(iterator, None)
                event("done", {"result": {"answer": "".join(parts), "chunks": len(parts)}})
            except (BrokenPipeError, ConnectionResetError):
                logger.info("client disconnected, stopping the stream")  # closing the generator ends the provider call
            except Exception as e:
                logger.exception("stream error")
                message = str(e) if isinstance(e, LlmError) else "internal error"
                with contextlib.suppress(OSError):
                    event("error", {"error": message})
            finally:
                close = getattr(iterator, "close", None)
                if close:
                    close()

    return Handler


def create_server(
    port: int = 0, host: str = "127.0.0.1", llm_factory: LlmFactory = default_factory, guard: Guard | None = None
) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(llm_factory, guard))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "3000"))
    server = create_server(port, os.environ.get("HOST", "127.0.0.1"))
    logger.info("cookbook API on http://localhost:%d%s", port, " (demo mode)" if demo_mode() else "")
    server.serve_forever()


if __name__ == "__main__":
    main()
