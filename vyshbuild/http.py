import logging
import os
import sqlite3
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

MAX_UPLOAD = 5 * 1024 * 1024
logger = logging.getLogger("vyshbuild")


def now():
    return datetime.now(UTC)


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str, **context):
        self.status = status
        self.detail = {"code": code, "message": message, **context}
        super().__init__(message)


def configure_errors(app: FastAPI):
    @app.exception_handler(ServiceError)
    async def service_error(request: Request, error: ServiceError):
        return JSONResponse(status_code=error.status, content={"error": error.detail})

    async def storage_error(request: Request, error: Exception):
        logger.exception("Local persistence failed", exc_info=error)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "persistence_error",
                    "message": "Не удалось сохранить или прочитать данные сервиса",
                }
            },
        )

    app.add_exception_handler(sqlite3.Error, storage_error)
    app.add_exception_handler(OSError, storage_error)


def client(url: str) -> httpx.Client:
    return httpx.Client(
        base_url=url,
        timeout=httpx.Timeout(float(os.getenv("HTTP_TIMEOUT", "15")), connect=3),
        trust_env=False,
    )


def call(peer: httpx.Client, service: str, method: str, path: str, **kwargs) -> httpx.Response:
    try:
        response = peer.request(method, path, **kwargs)
    except httpx.TimeoutException as error:
        raise ServiceError(
            504, "upstream_timeout", f"Сервис {service} не ответил вовремя", service=service
        ) from error
    except httpx.RequestError as error:
        raise ServiceError(
            503, "upstream_unavailable", f"Сервис {service} недоступен", service=service
        ) from error
    if response.is_error:
        status = (
            response.status_code if response.status_code in {404, 409, 413, 422, 503, 504} else 502
        )
        raise ServiceError(
            status,
            "upstream_error",
            f"Ошибка сервиса {service}",
            service=service,
            upstream_status=response.status_code,
        )
    return response


def decode(response: httpx.Response, model, service: str):
    try:
        return model.model_validate(response.json())
    except ValueError as error:
        raise ServiceError(
            502, "invalid_response", f"Некорректный ответ сервиса {service}", service=service
        ) from error
