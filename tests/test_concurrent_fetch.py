from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from gbfs_validator import GBFS
from gbfs_validator.feed import MAX_CONCURRENT_FETCHES
from gbfs_validator.fetch import Fetcher, FetchError

ROOT = "https://feed.test"
LANGUAGES = ("en", "fr", "de")
FILES = ("system_information", "vehicle_types", "system_regions", "system_alerts")


def _discovery() -> dict[str, Any]:
    return {
        "last_updated": 1640995200,
        "ttl": 0,
        "version": "2.3",
        "data": {
            lang: {"feeds": [{"name": n, "url": f"{ROOT}/{lang}/{n}.json"} for n in FILES]}
            for lang in LANGUAGES
        },
    }


class _EarlierRequestsFinishLater(Fetcher):
    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.Lock()
        self.started = 0
        self.in_flight = 0
        self.peak = 0

    def get_json(self, url: str) -> object:  # pyright: ignore[reportImplicitOverride]
        if url == f"{ROOT}/gbfs.json":
            return _discovery()
        with self.lock:
            self.started += 1
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            delay = 0.05 / self.started
        time.sleep(delay)
        with self.lock:
            self.in_flight -= 1
        if url == f"{ROOT}/fr/system_alerts.json":
            raise FetchError(url, "unreachable")
        return {"served_from": url}


def test_concurrent_fetches_keep_file_and_language_order() -> None:
    fetcher = _EarlierRequestsFinishLater()
    fetched = GBFS(f"{ROOT}/gbfs.json", fetcher=fetcher).get_files()

    assert 1 < fetcher.peak <= MAX_CONCURRENT_FETCHES
    by_type = {file["type"]: file["body"] for file in fetched["files"]}
    for name in FILES:
        assert [entry["lang"] for entry in by_type[name]] == list(LANGUAGES)
        for entry in by_type[name]:
            url = f"{ROOT}/{entry['lang']}/{name}.json"
            missing = url == f"{ROOT}/fr/system_alerts.json"
            assert entry["url"] == url
            assert entry["exists"] is not missing
            assert entry["body"] == (None if missing else {"served_from": url})


class _FileFetchCrashes(Fetcher):
    def get_json(self, url: str) -> object:  # pyright: ignore[reportImplicitOverride]
        if url == f"{ROOT}/gbfs.json":
            return _discovery()
        raise RuntimeError("not a fetch failure")


def test_an_unexpected_failure_in_a_worker_still_ends_the_run() -> None:
    with pytest.raises(RuntimeError, match="not a fetch failure"):
        GBFS(f"{ROOT}/gbfs.json", fetcher=_FileFetchCrashes()).validation()
