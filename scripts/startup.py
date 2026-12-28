import json
import re
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter

from scripts.company_stack import execute
from scripts.install_config import (
    CompanyId,
    Installation,
    create,
    private_bytes,
    read_profile,
    secure_directory,
    write_private,
)


@dataclass(frozen=True)
class Engine:
    architecture: str
    version: str
    compose: str

    def __str__(self) -> str:
        return f"Docker linux/{self.architecture} {self.version} · Compose {self.compose}"


def engine() -> Engine:
    try:
        endpoint = execute(
            "context",
            "inspect",
            "--format",
            '{{(index .Endpoints "docker").Host}}',
            capture=True,
            timeout=10,
        )
        if not endpoint.startswith("unix:///"):
            raise ValueError("Выберите локальный контекст Docker с сокетом Unix.")
        server = execute(
            "version",
            "--format",
            "{{.Server.Os}}/{{.Server.Arch}} {{.Server.Version}}",
            capture=True,
            timeout=15,
        )
        if not re.fullmatch(r"linux/[a-z0-9_]+ [0-9][a-zA-Z0-9.+_-]*", server):
            raise ValueError("Переключите Docker в режим контейнеров Linux.")
        compose = execute("compose", "version", "--short", capture=True, timeout=10)
    except FileNotFoundError:
        raise ValueError("Установите Docker с Compose и добавьте docker в PATH.") from None
    except (OSError, subprocess.SubprocessError):
        raise ValueError(
            "Запустите Docker и проверьте команды docker version и docker compose version."
        ) from None
    version = re.fullmatch(r"v?(\d+)\.\d+[a-zA-Z0-9.+_-]*", compose)
    if not version or int(version[1]) < 2:
        raise ValueError("Требуется Docker с подключаемым модулем Compose версии 2 или новее.")
    platform, number = server.split()
    return Engine(platform.split("/")[1], number, compose)


def port_for(home: Path, port: int | None = None) -> int:
    if port is not None and not 1024 <= port <= 65535:
        raise ValueError("Выберите номер порта от 1024 до 65535.")
    if home.exists() or home.is_symlink():
        secure_directory(home)
    reserved = {
        read_profile(home, p.parent.name).port
        for p in home.glob("*/profile.json")
        if not p.parent.name.startswith(".")
    }
    if port in reserved:
        raise ValueError(
            "Этот порт уже занят другой установкой. Укажите свободный или уберите --port."
        )
    for candidate in [port] if port is not None else range(53880, 53980):
        if candidate in reserved:
            continue
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", candidate))
        except OSError:
            continue
        return candidate
    if port is None:
        raise ValueError(
            "Нет свободного порта в диапазоне 53880–53979. Выберите другой через --port."
        )
    raise ValueError("Локальный порт занят или недоступен. Выберите другой через --port.")


def demo_profile(
    home: Path,
    org: str,
    *,
    name: str | None = None,
    port: int | None = None,
    subnet: str | None = None,
    showcase: bool = False,
) -> Installation:
    directory = home / TypeAdapter(CompanyId).validate_python(org)
    marker = directory / "showcase.json"
    if directory.exists() or directory.is_symlink():
        profile = read_profile(home, org)
        if profile.mode != "development":
            raise ValueError("Это не демонстрационный профиль. Выберите новый код компании.")
        if showcase and (
            profile.restored
            or not marker.is_file()
            or json.loads(private_bytes(marker)) != {"project": profile.project}
        ):
            raise ValueError("Эта установка не для показа. Выберите новый код компании.")
        if port is not None and port != profile.port:
            raise ValueError("У компании уже есть порт. Повторите запуск без --port.")
        if name is not None and name.strip() != profile.name:
            raise ValueError("Измените название в кабинете. Повторите запуск без --name.")
        if subnet and subnet != profile.subnet:
            raise ValueError("Подсеть уже задана в профиле. Запустите без --subnet.")
        return profile
    profile = create(
        home,
        org,
        name if name is not None else ("Тихий берег" if showcase else "Новая компания"),
        port_for(home, port),
        subnet=subnet,
    )
    if showcase:
        write_private(marker, {"project": profile.project})
    return profile
