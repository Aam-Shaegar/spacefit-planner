import re
import ssl
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from spacefit.domain.search import Extraction, Scope
from spacefit.domain.vision import Crop
from spacefit.service.errors import BadInput, Unavailable


class HttpExtractor:
    def __init__(
        self,
        address: str,
        key: str,
        version: str,
        development: bool = False,
        artifact: str | None = None,
    ):
        target = urlsplit(address)
        if (
            not target.hostname
            or target.username
            or target.query
            or target.fragment
            or len(key) < 32
            or not version
        ):
            raise ValueError("Проверьте адрес модели, версию и ключ")
        if target.scheme != "https" and not (
            development
            and target.scheme == "http"
            and target.hostname in {"localhost", "127.0.0.1", "ml", "candidate"}
        ):
            raise ValueError("В рабочей среде модель доступна по HTTPS")
        self.address = address.rstrip("/") + "/ml/v1/extract"
        self.key = key
        self.tls = ssl.create_default_context() if target.scheme == "https" else True
        if not (development and artifact is None) and not re.fullmatch(
            r"[a-f0-9]{64}", artifact or ""
        ):
            raise ValueError("Закрепите SHA-256 весов модели")
        self.version = version
        self.artifact = artifact

    def extract(self, scope: Scope, url: str, page: int, *, digest: str, crop: Crop) -> Extraction:
        try:
            response = httpx.post(
                self.address,
                json={
                    "org": scope.org,
                    "project": scope.project,
                    "url": url,
                    "page": page,
                    "digest": digest,
                    "crop": crop.model_dump(by_alias=True),
                },
                headers={"Authorization": "Bearer " + self.key},
                timeout=httpx.Timeout(36, connect=3),
                follow_redirects=False,
                trust_env=False,
                verify=self.tls,
            )
            if response.status_code == 422:
                raise BadInput("crop", "Проверьте границы и страницу чертежа")
            if response.status_code != 200 or len(response.content) > 2_000_000:
                raise Unavailable("Распознавание временно недоступно")
            if self.artifact and response.headers.get("X-Model-Artifact") != self.artifact:
                raise Unavailable("Не совпала контрольная сумма поставки модели")
            result = Extraction.model_validate_json(response.content)
        except (httpx.HTTPError, ValidationError) as exc:
            raise Unavailable("Не получен корректный ответ модели") from exc
        if result.version != self.version:
            raise Unavailable("Ответ не соответствует назначенной версии")
        return result
