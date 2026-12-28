import argparse
import hmac
import os
import re
import ssl
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from typing import Annotated
from urllib.parse import parse_qs, urlsplit

import cv2 as cv
import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, SecretStr

from recognition.input import decode
from recognition.network import Weights
from spacefit.domain.model import Identifier, Value
from spacefit.domain.search import Extraction
from spacefit.domain.vision import Crop
from spacefit.runtime import read_secrets
from spacefit.service.errors import BadInput, Unavailable


class ServiceIssue(Value):
    detail: str


class Availability(Value):
    ready: bool
    version: str
    artifact: str | None


class RequestFile(Value):
    org: Identifier
    project: Identifier
    url: SecretStr = Field(max_length=8192)
    digest: str = Field(pattern="^[0-9a-f]{64}$")
    page: int = Field(ge=0, lt=80)
    crop: Crop = Crop()


def permitted(payload: RequestFile, base: str) -> str:
    address = payload.url.get_secret_value()
    parts = urlsplit(address)
    approved = urlsplit(base)
    if (
        parts.scheme != approved.scheme
        or parts.netloc != approved.netloc
        or parts.fragment
        or parts.username
    ):
        raise ValueError("Недопустимый источник")
    prefix = f"{approved.path.rstrip('/')}/{payload.org}/{payload.project}/assets/"
    values = parse_qs(parts.query, max_num_fields=20)
    ttl = values.get("X-Amz-Expires", [])
    if not (
        re.fullmatch(re.escape(prefix) + r"[0-9a-f]{32}", parts.path)
        and len(ttl) == 1
        and 1 <= int(ttl[0]) <= 300
        and len(values.get("X-Amz-Signature", [])) == 1
    ):
        raise ValueError("Нарушена область доступа")
    return address


def download(payload: RequestFile, base: str) -> bytes:
    address = permitted(payload, base)
    data = bytearray()
    timeout = monotonic() + 12
    with httpx.stream(
        "GET",
        address,
        timeout=httpx.Timeout(8, connect=3),
        follow_redirects=False,
        trust_env=False,
        verify=ssl.create_default_context() if address.startswith("https:") else True,
    ) as response:
        if response.status_code != 200:
            raise Unavailable("Не удалось прочитать файл")
        for chunk in response.iter_raw(chunk_size=65536):
            if len(data) + len(chunk) > 20 * 1024**2:
                raise ValueError("Файл слишком большой")
            if monotonic() > timeout:
                raise Unavailable("Истекло время передачи")
            data.extend(chunk)
    if sha256(data).hexdigest() != payload.digest:
        raise ValueError("Содержимое изменилось")
    return bytes(data)


def make_app(weights: Weights, base: str, key: str, development: bool = False) -> FastAPI:
    parts = urlsplit(base)
    if (
        len(key) < 32
        or not parts.hostname
        or parts.query
        or parts.fragment
        or parts.username
        or not parts.path.strip("/")
    ):
        raise ValueError("Проверьте настройки доступа")
    if parts.scheme != "https" and not (
        development
        and parts.scheme == "http"
        and parts.hostname in {"127.0.0.1", "localhost", "storage"}
    ):
        raise ValueError("Требуется защищённое хранилище")
    service = FastAPI(
        title="SpaceFit Recognition",
        version="1.1",
        docs_url=None,
        redoc_url=None,
        responses={
            "default": {
                "model": ServiceIssue,
                "description": "Ошибка доступа, размера или обработки",
            }
        },
    )
    slots = BoundedSemaphore(2)

    @service.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        return JSONResponse({"detail": "Проверьте параметры извлечения"}, status_code=422)

    @service.get("/health/ready")
    def ready() -> Availability:
        return Availability(ready=True, version=weights.version, artifact=weights.artifact)

    @service.post(
        "/ml/v1/extract",
        responses={
            200: {
                "headers": {
                    "X-Model-Artifact": {"schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}
                }
            }
        },
    )
    def extract(
        body: RequestFile,
        response: Response,
        authorization: Annotated[
            HTTPAuthorizationCredentials | None,
            Depends(HTTPBearer(scheme_name="Inference", auto_error=False)),
        ],
    ) -> Extraction:
        if not authorization or not hmac.compare_digest(
            authorization.credentials.encode(), key.encode()
        ):
            raise HTTPException(401, "Отказано в доступе")
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "Все обработчики заняты")
        try:
            data = download(body, base)
            if weights.artifact:
                response.headers["X-Model-Artifact"] = weights.artifact
            return decode(data, body.page, body.crop, weights)
        except (BadInput, ValueError, cv.error) as error:
            raise HTTPException(422, "Проверьте страницу и выделенную область") from error
        except (Unavailable, httpx.HTTPError) as error:
            raise HTTPException(503, "Не удалось получить или обработать файл") from error
        finally:
            slots.release()

    return service


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=51912, type=int)
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    args = parser.parse_args()
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("Укажите сертификат и ключ TLS вместе")
    read_secrets("ml")
    cv.setNumThreads(1)
    weights = Weights.load(args.weights, args.sha256)
    service = make_app(
        weights,
        os.environ["SPACEFIT_ML_S3_BASE"],
        os.environ["SPACEFIT_ML_KEY"],
        os.getenv("SPACEFIT_ENV") == "development",
    )
    uvicorn.run(
        service,
        host=args.host,
        port=args.port,
        access_log=False,
        proxy_headers=False,
        ssl_certfile=args.tls_cert,
        ssl_keyfile=args.tls_key,
    )


if __name__ == "__main__":
    main()
