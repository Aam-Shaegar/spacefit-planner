import re
import subprocess
from hashlib import file_digest, sha256
from pathlib import Path
from typing import Annotated, BinaryIO

from pydantic import BaseModel, ConfigDict, Field

from scripts.build_inputs import revision
from scripts.company_stack import execute, images, resolve
from scripts.local import environment
from scripts.startup import engine

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    tag: str
    architecture: str
    configuration: Digest
    identifiers: list[Digest]
    layers: int = Field(gt=0)
    files: int = Field(gt=0)
    application_files: int = Field(gt=0, alias="applicationFiles")
    python: dict[str, str]

    def matches(self, current: str) -> bool:
        return current.startswith("sha256:") and current[7:] in self.identifiers


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    build: str = Field(pattern=r"^[a-f0-9]{20}$")
    commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    sha256: Digest
    distinct_layers: int = Field(gt=0, alias="distinctLayers")
    images: dict[str, Component]


def load(archive: BinaryIO) -> None:
    subprocess.run(
        ["docker", "image", "load", "--quiet"],
        stdin=archive,
        stdout=subprocess.DEVNULL,
        env=environment(),
        check=True,
        timeout=900,
    )


def expected(manifest: Manifest, architecture: str) -> dict[str, Component]:
    if manifest.build != revision():
        raise ValueError("Исходники этой установки отличаются от комплекта образов.")
    if set(manifest.images) != {"web", "api", "train", "ml"}:
        raise ValueError("Нужны образы api, ml, train и web.")
    tags: dict[str, Component] = {}
    for name, item in manifest.images.items():
        if item.architecture != architecture:
            raise ValueError("Для этого сервера требуется комплект linux/" + architecture)
        if item.tag != f"spacefit-{name}:bundle-{manifest.build}-{architecture}":
            raise ValueError("Неверная метка компонента " + name)
        if item.configuration not in item.identifiers:
            raise ValueError("В отчёте отсутствует конфигурация компонента " + name)
        if any(set(known.identifiers).intersection(item.identifiers) for known in tags.values()):
            raise ValueError("В комплекте повторяется образ.")
        tags[item.tag] = item
    return tags


def absent(tags: dict[str, Component]) -> dict[str, Component]:
    missing = {}
    for tag, component in tags.items():
        current = resolve(tag)
        if not current:
            missing[tag] = component
        elif not component.matches(current):
            raise ValueError("Тег уже занят другой сборкой. Сверьте образ " + tag)
    return missing


def install(source: Path, report: Path, checksum: str, *, apply: bool) -> dict:
    if not report.is_file() or report.is_symlink() or report.stat().st_size > 1024**2:
        raise ValueError("Выберите обычный файл отчёта сборки до 1 МиБ.")
    raw = report.read_bytes()
    if not re.fullmatch(r"[a-f0-9]{64}", checksum) or sha256(raw).hexdigest() != checksum:
        raise ValueError("Контрольная сумма отчёта не совпала.")
    manifest = Manifest.model_validate_json(raw)
    if not source.is_file() or source.is_symlink():
        raise ValueError("Выберите обычный файл архива контейнеров.")
    local = engine()
    tags = expected(manifest, local.architecture)
    runtime = {tag: manifest.images[name] for name, tag in images(manifest.build, False).items()}
    with source.open("rb") as archive:
        if file_digest(archive, "sha256").hexdigest() != manifest.sha256:
            raise ValueError("Контрольная сумма архива не совпала.")
        needed = bool(absent(tags))
        missing = absent(runtime)
        if apply and needed:
            archive.seek(0)
            load(archive)
            if absent(tags):
                raise ValueError("После загрузки не найдены проверенные образы.")
        if apply:
            for tag, component in missing.items():
                current = resolve(component.tag)
                if not component.matches(current):
                    raise ValueError("Проверьте образ перед регистрацией")
                execute("image", "tag", current, tag)
            if absent(runtime):
                raise ValueError("Не все образы установки зарегистрированы.")
    return {
        "commit": manifest.commit,
        "build": manifest.build,
        "architecture": local.architecture,
        "loadRequired": needed,
        "runtimeTags": sorted(missing),
        "applied": apply,
    }
