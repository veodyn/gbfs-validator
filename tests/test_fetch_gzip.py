from __future__ import annotations

import contextlib
import gzip
import http.server
import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from gbfs_validator.fetch import Fetcher, FetchError

GBFS_BODY = {"last_updated": 1, "ttl": 0, "version": "2.3", "data": {}}


@contextlib.contextmanager
def _encoded_server(payload: bytes, encoding: str) -> Iterator[tuple[str, list[str | None]]]:
    accepted: list[str | None] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # pyright: ignore[reportImplicitOverride]  # noqa: A002
            pass

        def do_GET(self) -> None:
            accepted.append(self.headers.get("Accept-Encoding"))
            self.send_response(200)
            self.send_header("Content-Encoding", encoding)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/gbfs.json", accepted
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("encoding", ["gzip", "GZIP"])
def test_gzip_is_requested_and_decoded(encoding: str) -> None:
    with _encoded_server(gzip.compress(json.dumps(GBFS_BODY).encode()), encoding) as (url, seen):
        assert Fetcher().get_json(url) == GBFS_BODY
    assert seen == ["gzip"]


def test_gzip_is_requested_when_auth_replaces_the_headers() -> None:
    auth = {"type": "bearer_token", "bearerToken": {"token": "tok"}}
    with _encoded_server(gzip.compress(json.dumps(GBFS_BODY).encode()), "gzip") as (url, seen):
        assert Fetcher(auth).get_json(url) == GBFS_BODY
    assert seen == ["gzip"]


def test_a_caller_supplied_accept_encoding_wins() -> None:
    auth = {"type": "headers", "headers": [{"key": "accept-encoding", "value": "identity"}]}
    with _encoded_server(json.dumps(GBFS_BODY).encode(), "identity") as (url, seen):
        assert Fetcher(auth).get_json(url) == GBFS_BODY
    assert seen == ["identity"]


_GZIPPED = gzip.compress(json.dumps(GBFS_BODY).encode())


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(b"{}", id="not-gzip"),
        pytest.param(_GZIPPED[:-9], id="truncated"),
        pytest.param(_GZIPPED[:10] + b"\xff" * 20, id="corrupt-deflate"),
    ],
)
def test_undecodable_gzip_is_a_fetch_error(payload: bytes) -> None:
    with _encoded_server(payload, "gzip") as (url, _), pytest.raises(FetchError) as excinfo:
        Fetcher().get_json(url)
    assert excinfo.value.url == url
