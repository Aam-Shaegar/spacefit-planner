import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from typing import Any

import httpx
from pydantic import EmailStr, TypeAdapter, ValidationError

from scripts import startup
from scripts.company_stack import ROOT, Stack, build, resolve, revision
from scripts.install_config import (
    Mode,
    create,
    private_bytes,
    questionnaire,
    read_customer,
    read_profile,
    secure_directory,
    write_private,
)
from scripts.smoke import web_ready


@contextmanager
def locked(directory: Path) -> Iterator[None]:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    secure_directory(directory)
    with (directory / ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def replace(path: Path, body: dict) -> None:
    temporary = path.with_name("." + token_urlsafe(12))
    write_private(temporary, body)
    os.replace(temporary, path)


def invitation(stack: Stack, *, recover: bool = False) -> None:
    ticket = {"email": stack.app.admin, "code": token_urlsafe(24)}
    stack.issue(ticket, recover)
    replace(stack.root / "first.json", {**ticket, "expires": int(time.time()) + 86340})


def access(stack: Stack) -> dict[str, Any]:
    state = stack.commission("manage")
    path = stack.root / "first.json"
    if state["activated"] or not state["pending"]:
        path.unlink(missing_ok=True)
    return state


def credentials(stack: Stack) -> dict[str, str]:
    path = stack.root / "first.json"
    if not path.exists():
        raise ValueError("Нет ожидающего кода на этом компьютере")
    ticket = json.loads(private_bytes(path))
    if ticket["expires"] <= time.time() or stack.app.admin != ticket["email"]:
        raise ValueError("Перевыпустите приглашение")
    return {"email": ticket["email"], "code": ticket["code"]}


def verify(stack: Stack) -> dict[str, Any]:
    base = f"http://127.0.0.1:{stack.app.port}"
    with httpx.Client(base_url=base, trust_env=False, timeout=8) as client:
        if not client.get("/health/ready").raise_for_status().json()["ready"]:
            raise ValueError("API ещё не готов")
        web_ready(client)
    results = {"org": stack.app.org, "mode": stack.app.mode, "version": stack.version, "web": True}
    for service in ("api", "worker"):
        print("Проверяется", service, flush=True)
        results[service] = stack.commission(service)
    return {**results, **access(stack)}


def verify_images(release: dict) -> None:
    for name, digest in release["images"].items():
        if resolve(name) != digest:
            raise ValueError(
                "Образ изменился или отсутствует. Восстановите проверенные образы выпуска."
            )


def activate(stack: Stack) -> None:
    stack.compose("up", "-d", "--wait", "--wait-timeout", "120", "api", "worker")


def deploy(stack: Stack, *, force: bool = False) -> dict:
    record = stack.root / "running.json"
    old = json.loads(private_bytes(record)) if record.exists() else None
    if old and old["version"] == stack.version and not force:
        verify_images(old)
    print("Проверяются образы", stack.version, flush=True)
    tags = build(stack.version, stack.local, force=force)
    stack.compose("config", "--quiet")
    if stack.local:
        stack.compose("up", "-d", "--wait", "--wait-timeout", "120", "db", "storage")
    print("Проверяются назначение базы и миграции", flush=True)
    migrated = stack.commission("migrate")
    stack.compose("run", "--rm", "-T", "grants")
    state = access(stack)
    if not stack.local:
        from scripts.model_routes import compatible, installed

        routes = installed(stack.root / stack.app.access, stack.app.org)
        if routes:
            compatible(routes, state)
            stack.commission("models")
    print("Запускаются сайт и обработчики", flush=True)
    try:
        activate(stack)
        results = verify(stack)
    except (OSError, subprocess.SubprocessError, httpx.HTTPError, ValueError):
        if not old or old["version"] == stack.version:
            raise
        print("Проверка обновления не пройдена. Возвращаются предыдущие образы.", file=sys.stderr)
        verify_images(old)
        previous = load(stack.root.parent, stack.app.org)
        activate(previous)
        verify(previous)
        raise ValueError(
            "Обновление не применено. Предыдущий выпуск восстановлен и проверен."
        ) from None
    if not state["activated"] and not state["pending"]:
        invitation(stack)
        results["pending"] = True
    if old and old["version"] != stack.version:
        replace(stack.root / "previous.json", old)
    replace(
        record, {"version": stack.version, "images": tags, "date": datetime.now(UTC).isoformat()}
    )
    return {**results, **migrated}


def load(home: Path, org: str, *, file: str = "running.json") -> Stack:
    app = read_profile(home, org)
    root = home / app.org
    release = root / file
    version = revision()
    if release.exists():
        version = json.loads(private_bytes(release))["version"]
        if not re.fullmatch(r"[a-f0-9]{20}", version):
            raise ValueError("Неверная запись о выпуске")
    return Stack(app, root, version)


def rollback(home: Path, org: str) -> dict:
    current = load(home, org)
    before = current.root / "previous.json"
    running = current.root / "running.json"
    previous = json.loads(private_bytes(before))
    record = json.loads(private_bytes(running))
    verify_images(previous)
    target = load(home, org, file="previous.json")
    activate(target)
    result = verify(target)
    replace(running, previous)
    replace(before, record)
    return result


def demo_sign_in(stack: Stack) -> str:
    if not stack.local:
        raise ValueError("Для рабочего входа откройте ссылку из своей почты")
    with httpx.Client(base_url=stack.app.origin, trust_env=False, timeout=10) as client:
        login = client.post("/api/v1/session").raise_for_status().json()
        if login["org"] != stack.app.org:
            raise ValueError("Порт занят другим сайтом")
        client.post("/api/v1/auth/email", json={"email": stack.app.admin}).raise_for_status()
    body = stack.letter(stack.app.admin).get("body", "")
    found = re.search(re.escape(stack.app.origin) + r"/#login=[\w-]{36,96}", body)
    if not found:
        raise ValueError("Не получено локальное письмо")
    return found[0]


def private_screen() -> None:
    if not sys.stdout.isatty():
        raise ValueError("Показывать коды можно только в интерактивном терминале")


def demo_invite(stack: Stack, info: dict[str, Any]) -> dict[str, str] | None:
    if not stack.local:
        raise ValueError("Для рабочего входа откройте ссылку из своей почты")
    if info["activated"]:
        return None
    path = stack.root / "first.json"
    if (
        not info["pending"]
        or not path.exists()
        or json.loads(private_bytes(path))["expires"] <= time.time()
    ):
        invitation(stack)
    return credentials(stack)


def open_demo(stack: Stack, info: dict[str, Any]) -> None:
    private_screen()
    entry = demo_invite(stack, info)
    if entry:
        print("Укажите в профиле", entry["email"])
        print("Код подключения", entry["code"])
        print("В окне «Мой профиль» введите код приглашения и нажмите «Подключить приложение».")
    url = demo_sign_in(stack)
    if not webbrowser.open(url):
        print(url)


def start_demo(home: Path, args: argparse.Namespace) -> None:
    showcase = args.action == "showcase"
    if not showcase and not args.no_open and not sys.stdout.isatty():
        raise ValueError("Для автоматического запуска без входа добавьте --no-open.")
    print(startup.engine(), flush=True)
    profile = startup.demo_profile(
        home, args.org, name=args.name, port=args.port, subnet=args.subnet, showcase=showcase
    )
    root = home / profile.org
    stack = Stack(profile, root, revision())
    record = root / "running.json"
    if (root / "switch.json").exists():
        raise ValueError("Проверьте незавершённое переключение. Выполните up.")
    live = False
    if record.exists():
        saved = json.loads(private_bytes(record))
        if stack.version == saved["version"]:
            verify_images(saved)
            services = stack.compose("ps", "--services", "--status", "running", capture=True)
            live = {"api", "worker", "db", "storage"} <= set(services.splitlines())
    state = verify(stack) if live else deploy(stack)
    if showcase:
        example = stack.showcase()
        print("Планировок", example["published"], "· свободных квартир", example["available"])
        if example["status"] == "edited":
            print(
                "Каталог уже редактировали. Изменения сохранены. Для нового примера выберите другой код."
            )
    print("Адрес компании", profile.origin)
    print("Локальная демонстрация готова. Используйте только вымышленные контакты и планы.")
    if showcase:
        print("Для входа в кабинет выполните python -m scripts.company demo", profile.org)
        if not args.no_open:
            webbrowser.open(profile.origin)
    elif args.no_open:
        print("Для входа выполните python -m scripts.company enter", profile.org)
    else:
        open_demo(stack, state)


def main() -> None:
    cli = argparse.ArgumentParser(description="Отдельная установка SpaceFit для одной компании")
    cli.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("SPACEFIT_HOME", ROOT / ".local" / "companies")),
    )
    commands = cli.add_subparsers(dest="action", required=True)
    doctor = commands.add_parser(
        "doctor", help="Проверить локальный Docker и свободный порт до установки"
    )
    doctor.add_argument("--port", type=int)
    for command, slug, help_text in (
        ("demo", "showroom", "Создать или повторно открыть демонстрацию компании"),
        ("showcase", "coast", "Показать покупателю сайт с вымышленными квартирами"),
    ):
        demo = commands.add_parser(command, help=help_text)
        demo.add_argument("org", nargs="?", default=slug)
        demo.add_argument("--name", help="Начальное название новой компании")
        demo.add_argument(
            "--port",
            type=int,
            help="Локальный порт, по умолчанию первый свободный от 53880 до 53979",
        )
        demo.add_argument("--subnet", help="Свободная подсеть контейнеров IPv4 от /24 до /28")
        demo.add_argument(
            "--no-open", action="store_true", help="Запуск без браузера и показа кода"
        )
    bundle = commands.add_parser(
        "images", help="Проверить и зарегистрировать готовые образы выпуска"
    )
    bundle.add_argument("archive", type=Path)
    bundle.add_argument("--report", type=Path, required=True, help="Отчёт проверки четырёх образов")
    bundle.add_argument("--sha256", required=True, help="Согласованная контрольная сумма отчёта")
    bundle.add_argument(
        "--apply", action="store_true", help="Загрузить проверенный архив и подготовить теги"
    )
    init = commands.add_parser("init", help="Создать изолированный профиль без запуска")
    init.add_argument("org")
    init.add_argument("--name", required=True)
    init.add_argument("--port", type=int, default=53880)
    init.add_argument(
        "--ca-file", type=Path, help="Открытые сертификаты внутренних удостоверяющих центров в PEM"
    )
    init.add_argument("--subnet", help="Свободная подсеть контейнеров IPv4 от /24 до /28")
    kind = init.add_mutually_exclusive_group(required=True)
    kind.add_argument("--demo", action="store_true")
    kind.add_argument(
        "--production",
        type=Path,
        nargs="?",
        const=Path("-"),
        help="Пошаговая настройка или закрытый JSON",
    )
    kind.add_argument(
        "--staging",
        type=Path,
        nargs="?",
        const=Path("-"),
        help="Настроить отдельный приёмочный стенд",
    )
    archive = commands.add_parser("seal", help="Зашифровать активные настройки для переноса")
    archive.add_argument("org")
    archive.add_argument("--output", type=Path, required=True)
    archive.add_argument("--recipient", type=Path, required=True)
    restore = commands.add_parser(
        "unseal", help="Восстановить профиль в новом каталоге без запуска"
    )
    restore.add_argument("org")
    restore.add_argument("--archive", type=Path, required=True)
    restore.add_argument("--identity", type=Path, required=True)
    restore.add_argument("--sha256", required=True)
    restore.add_argument(
        "--infrastructure", type=Path, help="Закрытый JSON новых подключений к инфраструктуре"
    )
    restore.add_argument("--ca-file", type=Path)
    restore.add_argument("--port", type=int)
    restore.add_argument("--subnet")
    restore.add_argument(
        "--check", action="store_true", help="Только проверить архив без записи профиля"
    )
    for task, help_text in (
        ("up", "Собрать и запустить, при необходимости обновить"),
        ("models", "Проверить и подключить службы распознавания планов"),
        ("connections", "Проверить и подключить CRM, оплату и источники квартир"),
        ("verify", "Сверить службы, доступы, хранилище и почту"),
        ("status", "Показать контейнеры"),
        ("stop", "Остановить без удаления данных"),
        ("rollback", "Вернуть образы предыдущей совместимой версии"),
        ("code", "Показать первый код в закрытом терминале"),
        ("invite", "Заменить первое приглашение до активации"),
        ("recover", "Восстановить единственного администратора"),
        ("mail", "Показать последнее письмо локального стенда"),
        ("enter", "Открыть локальную ссылку первого администратора"),
    ):
        parser = commands.add_parser(task, help=help_text)
        parser.add_argument("org")
        if task == "models":
            choice = parser.add_mutually_exclusive_group()
            choice.add_argument("--file", type=Path, help="Закрытый JSON с адресами и ключом")
            choice.add_argument("--disable", action="store_true", help="Отключить распознавание")
            parser.add_argument("--apply", action="store_true")
            parser.add_argument("--rotate", action="store_true")
        if task == "connections":
            spec = parser.add_mutually_exclusive_group()
            spec.add_argument("--file", type=Path, help="Закрытый JSON-файл подключений")
            spec.add_argument("--undo", action="store_true", help="Вернуть предыдущую конфигурацию")
            parser.add_argument(
                "--apply", action="store_true", help="Применить изменения и перезапустить процессы"
            )
            parser.add_argument(
                "--rotate", action="store_true", help="Разрешить замену ключей имеющихся профилей"
            )
        if task == "up":
            parser.add_argument("--rebuild", action="store_true")
        if task == "mail":
            parser.add_argument("--address")
        if task in ("rollback", "recover"):
            parser.add_argument("--confirm", required=True)
    args = cli.parse_args()
    home = args.home.expanduser().absolute()
    if args.action == "doctor":
        print(startup.engine())
        print("Свободный порт для новой установки", startup.port_for(home, args.port))
        print("Сборка", revision())
        return
    if args.action == "images":
        from scripts.bundle import install

        with locked(home) if args.apply else nullcontext():
            image_status = install(args.archive, args.report, args.sha256, apply=args.apply)
        print(json.dumps(image_status, ensure_ascii=False))
        print(
            "Образы проверены и подготовлены."
            if args.apply
            else "Комплект проверен. Для установки добавьте --apply."
        )
        return
    with locked(home):
        if args.action in {"demo", "showcase"}:
            start_demo(home, args)
            return
        if args.action == "init":
            file = args.production or args.staging
            customer = (
                questionnaire() if file == Path("-") else (read_customer(file) if file else None)
            )
            mode: Mode = (
                "development" if args.demo else ("staging" if args.staging else "production")
            )
            profile = create(
                home,
                args.org,
                args.name,
                args.port,
                mode=mode,
                customer=customer,
                subnet=args.subnet,
                ca_file=args.ca_file,
            )
            print("Создан закрытый профиль", profile.org, profile.mode)
            return
        if args.action == "unseal":
            from scripts.profile_vault import unseal

            restored = unseal(
                home,
                args.org,
                args.archive,
                args.identity,
                args.sha256,
                customer=read_customer(args.infrastructure) if args.infrastructure else None,
                ca_file=args.ca_file,
                port=args.port,
                subnet=args.subnet,
                check=args.check,
            )
            if args.check:
                print("Архив профиля проверен", restored.org, restored.mode)
                return
            print("Восстановлен профиль", restored.org, restored.mode)
            print("До запуска сверьте базу, хранилище, доступы и остановите исходные процессы.")
            return
        stack = load(home, args.org)
        if (stack.root / "switch.json").exists():
            from scripts.connections import recover_switch

            if args.action == "up":
                recover_switch(stack)
            elif args.action not in ("status", "stop"):
                raise ValueError("Прервано переключение подключений. Сначала выполните up.")
        if args.action == "seal":
            from scripts.profile_vault import seal

            print(json.dumps(seal(stack, args.output, args.recipient)))
            return
        if args.action == "models":
            from scripts.connections import activate_changes
            from scripts.model_routes import active, prepare_models, summary
            from scripts.model_routes import report as model_report

            if args.rotate and not args.file:
                cli.error("Для замены ключа укажите --file")
            if args.file or args.disable:
                batch = prepare_models(stack, args.file, rotate=args.rotate)
                if not args.apply:
                    print("Предварительная проверка. Изменения не применены.")
                    print(json.dumps(summary(active(stack.app.org, batch.files["worker"]))))
                    return
                activate_changes(stack, batch)
                print("Изменения применены" if batch.changed else "Изменений нет")
            elif args.apply:
                cli.error("Укажите --file или --disable")
            print(json.dumps(model_report(load(home, args.org))))
            return
        if args.action == "connections":
            from scripts.connections import activate_changes, prepare, show, undo

            if args.rotate and not args.file:
                cli.error("Для замены ключей укажите --file")
            if args.undo:
                if not args.apply:
                    cli.error("Для возврата подключений нужен --apply")
                undo(stack)
                print("Возвращена предыдущая версия подключений")
            elif args.file:
                proposal = prepare(stack, args.file, rotate=args.rotate)
                if not args.apply:
                    print("Предварительная проверка. Изменения не применены.")
                    print(json.dumps(proposal.summary(), ensure_ascii=False))
                    return
                activate_changes(stack, proposal)
                print("Подключения применены" if proposal.changed else "Изменений нет")
            elif args.apply:
                cli.error("Укажите --file или --undo")
            print(json.dumps(show(load(home, args.org)), ensure_ascii=False))
            return
        if args.action in ("recover", "rollback") and args.confirm != stack.app.org:
            cli.error("Для подтверждения повторите идентификатор организации")
        if args.action == "up":
            stack = Stack(stack.app, stack.root, revision())
            report = deploy(stack, force=args.rebuild)
        elif args.action == "verify":
            if (stack.root / "running.json").exists():
                verify_images(json.loads(private_bytes(stack.root / "running.json")))
            report = verify(stack)
        elif args.action == "rollback":
            report = rollback(home, args.org)
        elif args.action == "status":
            stack.compose("ps")
            return
        elif args.action == "stop":
            stack.compose("stop")
            return
        elif args.action in ("invite", "recover"):
            invitation(stack, recover=args.action == "recover")
            print("Код перевыпущен. Для просмотра используйте команду code.")
            return
        elif args.action == "mail":
            private_screen()
            address = TypeAdapter(EmailStr).validate_python(args.address or stack.app.admin)
            print(stack.letter(address).get("body", "Для адреса нет свежего письма"))
            return
        else:
            private_screen()
            if args.action == "enter":
                if not stack.local:
                    raise ValueError("Для рабочего входа откройте ссылку из своей почты")
                open_demo(stack, access(stack))
            else:
                access(stack)
                entry = credentials(stack)
                print("Укажите в профиле", entry["email"])
                print("Код подключения", entry["code"])
            return
        print(json.dumps(report, ensure_ascii=False))
        print("Адрес компании", stack.app.origin)
        if report["pending"]:
            print(
                "Приглашение ожидает активации. Используйте команду",
                "enter" if stack.local else "code",
                args.org,
            )


if __name__ == "__main__":
    try:
        main()
    except ValidationError as error:
        fields = [".".join(map(str, item["loc"])) for item in error.errors(include_input=False)]
        raise SystemExit("Проверьте параметры " + ", ".join(fields)) from None
    except (OSError, subprocess.SubprocessError, httpx.HTTPError, ValueError) as error:
        detail = str(error) if type(error) is ValueError else type(error).__name__
        raise SystemExit("Операция прервана. " + detail) from None
