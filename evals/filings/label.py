"""Local web page for labeling filings by hand. Model output is never shown."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import Any

from pydantic import ValidationError

from .schema import GUIDANCE_VALUES, Extraction
from .store import Store

PAGE = Path(__file__).with_name("label.html")


def make_server(store: Store, port: int = 8765) -> ThreadingHTTPServer:
    docs = {doc["id"]: doc for doc in store.iter_documents()}
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def reply(self, code: int, body: Any, kind: str = "application/json") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def is_local(self) -> bool:
            """Refuse other websites that try to reach this server from the browser."""
            port_ = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port_}", f"localhost:{port_}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (
                origin is None or origin.removeprefix("http://") in hosts
            )

        def do_GET(self) -> None:
            if not self.is_local():
                return self.reply(403, {"error": "forbidden"})
            if self.path == "/":
                return self.reply(200, PAGE.read_bytes(), "text/html")
            if self.path == "/api/list":
                labels = store.labels()
                return self.reply(
                    200,
                    {
                        "fields": {k: v.description for k, v in Extraction.model_fields.items()},
                        "guidance": GUIDANCE_VALUES,
                        "docs": [
                            {"id": i, "ticker": d["ticker"], "filed": d["filed_date"], "label": labels.get(i)}
                            for i, d in docs.items()
                        ],
                    },
                )
            doc = docs.get(self.path.removeprefix("/api/doc/"))
            if doc:
                return self.reply(200, {"text": doc["text"], "url": doc["url"]})
            return self.reply(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self.is_local() or self.headers.get("Content-Type") != "application/json":
                return self.reply(403, {"error": "forbidden"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                with lock:
                    store.save_label(
                        docs[body["id"]],
                        body["status"],
                        body.get("values"),
                        str(body.get("note", "")),
                        datetime.now(timezone.utc).isoformat(),
                    )
                    saved = store.labels()[body["id"]]
            except ValidationError as exc:
                first = exc.errors()[0]
                return self.reply(400, {"error": f"{first['loc'][0]}: {first['msg']}"})
            except (KeyError, ValueError, TypeError) as exc:
                return self.reply(400, {"error": f"Bad request: {exc}"})
            return self.reply(200, saved)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
