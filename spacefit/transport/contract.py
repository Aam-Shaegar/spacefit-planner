from typing import Any

from fastapi import FastAPI

from spacefit.domain.model import Value
from spacefit.transport.context import WIDGET_ROUTES

PUBLIC = {
    ("post", "session"),
    ("post", "auth/verify"),
    ("get", "brand/{org}/{digest}"),
    ("post", "shared"),
    ("post", "widget"),
}
PROJECT_ROUTES = {
    "furniture",
    "searches",
    "layouts",
    "workspace",
    "project",
    "invitations",
    "comments",
    "plans",
    "shares",
    "jobs",
    "exports",
    "assets",
    "choices",
    "contacts",
    "leads",
    "comparisons",
    "extractions",
    "reviews",
}


class FieldError(Value):
    field: str
    code: str | None = None


class Failure(Value):
    detail: str
    current: str | None = None
    errors: tuple[FieldError, ...] | None = None


def signed_body(model: type[Value]) -> dict:
    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": model.model_json_schema()}},
        }
    }


def binary_response(media: str) -> dict:
    return {200: {"content": {media: {"schema": {"type": "string", "format": "binary"}}}}}


def header(name: str, description: str) -> dict:
    return {
        "name": name,
        "in": "header",
        "required": False,
        "description": description,
        "schema": {"type": "string"},
    }


class SpaceFitAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        if self.openapi_schema is not None:
            return self.openapi_schema
        schema = super().openapi()
        schema["components"]["securitySchemes"].update(
            Browser={"type": "apiKey", "in": "cookie", "name": self.state.cookie},
            Widget={
                "type": "apiKey",
                "in": "header",
                "name": "Authorization",
                "description": "Widget и ключ через пробел",
            },
        )
        for path, methods in schema["paths"].items():
            if not path.startswith("/api/v1/"):
                continue
            tail = path.removeprefix("/api/v1/")
            family = tail.split("/")[0]
            for method, operation in methods.items():
                if (method, tail) in PUBLIC or family in {"sync", "hooks"}:
                    continue
                operation["security"] = [{"Browser": []}]
                if family in WIDGET_ROUTES:
                    operation["security"].append({"Widget": []})
                if tail == "widget/units":
                    operation["security"] = [{"Widget": []}]
                if family in PROJECT_ROUTES:
                    operation.setdefault("parameters", []).append(
                        header(
                            "X-Project-Id",
                            "Идентификатор проекта. По умолчанию используется первый доступный.",
                        )
                    )
                if tail == "searches" and method == "post":
                    operation["parameters"].append(
                        header(
                            "X-Comparison-Id",
                            "Номер подтверждённого платного сравнения из /comparisons/quote",
                        )
                    )
        return schema
