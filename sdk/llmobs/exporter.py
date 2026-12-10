"""Background exporter: batches spans and POSTs them to the collector.

Never blocks or raises in the caller's request path. If the collector is down,
batches are retried a few times and then dropped with a warning.
"""

from __future__ import annotations

import atexit
import json
import logging
import queue
import threading
import time
import urllib.request
from typing import Any

from . import config

log = logging.getLogger("llmobs")

_BATCH = 50
_FLUSH_EVERY = 1.0  # seconds


def _default(o: Any) -> Any:
    if hasattr(o, "model_dump"):
        return o.model_dump(mode="json", exclude_none=True)
    if isinstance(o, (set, tuple)):
        return list(o)
    if isinstance(o, bytes):
        return f"<{len(o)} bytes>"
    return str(o)


class Exporter:
    def __init__(self) -> None:
        self._q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=10_000)
        self._thread = threading.Thread(target=self._run, name="llmobs-exporter", daemon=True)
        self._thread.start()
        atexit.register(self.flush)

    def submit(self, span: dict[str, Any]) -> None:
        if not config.enabled:
            return
        try:
            self._q.put_nowait(span)
        except queue.Full:
            log.warning("llmobs: export queue full, dropping span")

    def _drain(self) -> list[dict[str, Any]]:
        batch = []
        while len(batch) < _BATCH:
            try:
                batch.append(self._q.get_nowait())
            except queue.Empty:
                break
        return batch

    def _send(self, batch: list[dict[str, Any]]) -> None:
        body = json.dumps({"spans": batch}, default=_default).encode()
        req = urllib.request.Request(
            config.endpoint.rstrip("/") + "/api/ingest",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    resp.read()
                return
            except Exception as e:  # noqa: BLE001 - never crash the host app
                if attempt == 2:
                    log.warning("llmobs: dropped %d spans, collector unreachable: %s", len(batch), e)
                else:
                    time.sleep(0.5 * (attempt + 1))

    def _run(self) -> None:
        while True:
            time.sleep(_FLUSH_EVERY)
            while batch := self._drain():
                self._send(batch)

    def flush(self) -> None:
        """Send everything queued now. Called automatically at interpreter exit."""
        while batch := self._drain():
            self._send(batch)


_exporter: Exporter | None = None
_lock = threading.Lock()


def get_exporter() -> Exporter:
    global _exporter
    if _exporter is None:
        with _lock:
            if _exporter is None:
                _exporter = Exporter()
    return _exporter
