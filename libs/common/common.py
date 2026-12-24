"""Code the services share: settings, logs, and request ids."""

import json
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response

from libs.data.dataset import DEFAULT_DATASET_PATH
from libs.data.kernel import DEFAULT_KERNEL_DIR

request_id: ContextVar[str] = ContextVar("request_id", default="-")


@dataclass(frozen=True)
class Settings:
    repo: Path = DEFAULT_KERNEL_DIR
    dataset: Path = DEFAULT_DATASET_PATH
    hunter_db: Path = Path("data/hunter/hunts.db")
    runs_dir: Path = Path("runs")
    daily_budget_usd: float = 1.00
    hunt_workers: int = 1

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        default = cls()
        return cls(
            repo=Path(env.get("REG_HUNT_REPO", default.repo)),
            dataset=Path(env.get("REG_HUNT_DATASET", default.dataset)),
            hunter_db=Path(env.get("HUNTER_DB", default.hunter_db)),
            runs_dir=Path(env.get("RUNS_DIR", default.runs_dir)),
            daily_budget_usd=float(env.get("HUNT_DAILY_BUDGET_USD", default.daily_budget_usd)),
            hunt_workers=int(env.get("HUNT_WORKERS", default.hunt_workers)),
        )


# -- Logs: one JSON object per line, easy to search in Docker or Kubernetes ----------


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "service": record.name,
            "request_id": request_id.get(),
            "message": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            entry.update(extra)
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def get_logger(service: str) -> logging.Logger:
    logger = logging.getLogger(service)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def add_request_logging(app: FastAPI, logger: logging.Logger) -> None:
    """Give each request an id (or keep the caller's), and log it with its timing.

    The id goes back in the X-Request-ID header. When one service calls another, it
    passes the id along, so one user action can be followed across all services.
    """

    @app.middleware("http")
    async def log_requests(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        token = request_id.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id.reset(token)
        response.headers["X-Request-ID"] = rid
        if request.url.path != "/healthz":  # Health checks every few seconds are noise.
            fields = {
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000),
            }
            logger.info("request", extra={"fields": {**fields, "request_id": rid}})
        return response
