import json
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self

from pydantic import Field, SecretStr, model_validator

from scripts.install_config import CompanyId, Strict, check_https, private_bytes

if TYPE_CHECKING:
    from scripts.company_stack import Stack
    from scripts.connections import Proposal


ROUTES = "SPACEFIT_MODEL_ROUTES"
KEY = "SPACEFIT_ML_KEY"


class Endpoint(Strict):
    url: str
    version: Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]

    @model_validator(mode="after")
    def check(self) -> Self:
        check_https(self.url)
        return self


class Routes(Strict):
    org: CompanyId
    primary: Endpoint
    candidate: Endpoint | None = None

    @model_validator(mode="after")
    def separate(self) -> Self:
        if self.candidate and (
            self.primary.url == self.candidate.url
            or self.primary.version == self.candidate.version
            or self.primary.sha256 == self.candidate.sha256
        ):
            raise ValueError("Нужны разные адреса, версии и сборки")
        return self

    def sources(self) -> tuple[Endpoint, ...]:
        return (self.primary, self.candidate) if self.candidate else (self.primary,)

    def options(self) -> dict[str, str]:
        result = {}
        for prefix, item in zip(("SF_ML", "SF_CANDIDATE"), self.sources(), strict=False):
            result[prefix + "_URL"] = item.url
            result[prefix + "_VERSION"] = item.version
            result[prefix + "_SHA256"] = item.sha256
        return result


class Registration(Routes):
    key: SecretStr = Field(min_length=32, max_length=512)


def active(org: str, worker: dict[str, str]) -> Routes | None:
    if ROUTES not in worker and KEY not in worker:
        return None
    try:
        routes = Routes.model_validate_json(worker[ROUTES])
        key = worker[KEY]
        if (
            routes.org != org
            or not key.isascii()
            or not key.isprintable()
            or " " in key
            or not 32 <= len(key) <= 512
        ):
            raise ValueError
        return routes
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Проверьте параметры распознавания") from None


def installed(folder: Path, org: str) -> Routes | None:
    if not (folder / "worker.json").is_file():
        return None
    return active(org, json.loads((folder / "worker.json").read_bytes()))


def summary(routes: Routes | None) -> dict[str, str | None]:
    return {
        "primary": routes.primary.version if routes else None,
        "candidate": routes.candidate.version if routes and routes.candidate else None,
    }


def report(stack: "Stack") -> dict[str, str | None]:
    from scripts.connections import current

    files, _ = current(stack)
    return summary(active(stack.app.org, files["worker"]))


def prepare_models(stack: "Stack", path: Path | None, *, rotate: bool = False) -> "Proposal":
    from scripts.connections import Proposal, current, unique, validate

    files, records = current(stack)
    worker = files["worker"]
    previous = active(stack.app.org, worker)
    old = worker.copy()
    if path:
        try:
            registration = Registration.model_validate(
                json.loads(private_bytes(path), object_pairs_hook=unique)
            )
            if registration.org != stack.app.org:
                raise ValueError
            key = registration.key.get_secret_value()
            next_routes = Routes.model_validate(registration.model_dump(exclude={"key"}))
            worker[KEY] = key
            worker[ROUTES] = next_routes.model_dump_json()
            validate(stack.app.org, files, records)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ValueError(
                "Проверьте организацию, HTTPS, версии, суммы сборок и служебный ключ"
            ) from None
        if previous:
            hosts = {entry.url for entry in previous.sources()}
            if old[KEY] != key and not rotate:
                raise ValueError("Для замены ключа укажите --rotate")
            if old[KEY] == key and any(entry.url not in hosts for entry in next_routes.sources()):
                raise ValueError("Для новых адресов задайте новый ключ и укажите --rotate")
    else:
        worker.pop(KEY, None)
        worker.pop(ROUTES, None)
    return Proposal(
        stack.app.org, stack.app.project, stack.app.access, files, records, old != worker
    )


def compatible(routes: Routes | None, state: dict) -> None:
    usage = state.get("modelUse")
    if not isinstance(usage, dict) or not {"pending", "known", "policy"} <= usage.keys():
        raise ValueError("Сначала обновите приложение командой up")
    versions = {item.version: item.sha256 for item in routes.sources()} if routes else {}
    if set(usage["pending"]) - versions.keys():
        raise ValueError("Завершите ожидающие задания распознавания перед сменой модели")
    if any(usage["known"].get(version, digest) != digest for version, digest in versions.items()):
        raise ValueError("Для новых весов укажите новую версию модели")
    policy = usage["policy"]
    if policy and (
        (routes and routes.primary.version != policy["baseline"])
        or (
            policy["phase"] != "primary"
            and (
                not routes
                or not routes.candidate
                or routes.candidate.version != policy["candidate"]
                or routes.candidate.sha256 != policy["artifact"]
            )
        )
    ):
        raise ValueError("Сверьте базовую версию и завершите активное испытание в кабинете")
