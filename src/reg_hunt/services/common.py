"""Code every service shares: settings, logs, request ids, and HTTP calls with retries."""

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

import httpx
from fastapi import FastAPI, Request, Response

from reg_hunt.dataset import DEFAULT_DATASET_PATH
from reg_hunt.kernel import DEFAULT_KERNEL_DIR
from reg_hunt.world.world import DEFAULT_WORLD_DIR

request_id: ContextVar[str] = ContextVar("request_id", default="-")


@dataclass(frozen=True)
class Settings:
    repo: Path = DEFAULT_KERNEL_DIR
    dataset: Path = DEFAULT_DATASET_PATH
    world_dir: Path = DEFAULT_WORLD_DIR
    world_url: str = "http://localhost:8001"
    knowledge_url: str = "http://localhost:8002"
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
            world_dir=Path(env.get("REG_HUNT_WORLD_DIR", default.world_dir)),
            world_url=env.get("WORLD_URL", default.world_url),
            knowledge_url=env.get("KNOWLEDGE_URL", default.knowledge_url),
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


# -- Calling another service ---------------------------------------------------------


class ServiceError(RuntimeError):
    """Another service failed or could not be reached, even after retries."""


def call_service(
    method: str,
    url: str,
    *,
    json_body: Any = None,
    params: dict[str, Any] | None = None,
    attempts: int = 3,
    timeout: float = 10.0,
    backoff: float = 0.5,
    transport: httpx.BaseTransport | None = None,
) -> Any:
    """Call another service and return its JSON. Retries on network errors and 5xx.

    A 4xx answer is not retried: the request itself is wrong, so trying again will not
    help. Waits grow each time (0.5 s, 1 s, 2 s...), so a struggling service gets room
    to recover instead of more load.
    """
    headers = {"X-Request-ID": request_id.get()} if request_id.get() != "-" else {}
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            with httpx.Client(timeout=timeout, transport=transport) as client:
                response = client.request(
                    method, url, json=json_body, params=params, headers=headers
                )
            if response.status_code < 500:
                if response.status_code >= 400:
                    raise ServiceError(f"{method} {url} -> {response.status_code}: {response.text}")
                return response.json()
            last_error = f"{response.status_code}: {response.text[:200]}"
        except httpx.HTTPError as error:
            last_error = f"{type(error).__name__}: {error}"
        if attempt < attempts:
            time.sleep(backoff * 2 ** (attempt - 1))
    raise ServiceError(f"{method} {url} failed after {attempts} attempts. Last error: {last_error}")
