import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from email import message_from_bytes, policy
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Event

import pyotp
from aiosmtpd.controller import Controller

from scripts.fetch_tools import install, verified
from scripts.local import api, environment, free_port, postgres, process, storage, wait_ready
from scripts.smoke import smoke
from spacefit.repository.db import Database, migrate, uid
from spacefit.repository.identity import create_project
from spacefit.repository.seed import seed
from spacefit.repository.staff import grant

ROOT = Path(".local/lab")
OWNER = "owner@example.com"
MODELS = Path(".local/models")
BUILDS: tuple[tuple[str, str, list[str]], ...] = (
    ("v1", "sf-vision-1.0", []),
    ("v2", "sf-vision-1.1", ["--initial", "541"]),
)


def prepare() -> None:
    install(Path(".tools"))
    for args in (["ci", "--ignore-scripts"], ["run", "check"], ["run", "build"]):
        subprocess.run(["npm", *args], cwd="web", check=True)
    for name, version, options in BUILDS:
        model = MODELS / name
        if not model.exists():
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "training.train",
                    str(model),
                    "--groups",
                    "48",
                    "--version",
                    version,
                    *options,
                ],
                env=environment(),
                check=True,
            )
        if not (model / "validation.json").exists():
            subprocess.run(
                [sys.executable, "-m", "training.evaluate", str(model)],
                env=environment(),
                check=True,
            )
    subprocess.run(
        [sys.executable, "-m", "training.examples", ".local/examples"],
        env=environment(),
        check=True,
    )


class Letterbox:
    def __init__(self, path: Path):
        self.path = path

    async def handle_DATA(self, server, session, envelope):
        if not envelope.mail_from.endswith("@example.invalid"):
            return "550 Это локальный приёмник SpaceFit"
        body = message_from_bytes(envelope.content, policy=policy.default).get_content()
        if not isinstance(body, str):
            return "550 Требуется текст письма"
        with TemporaryDirectory(dir=self.path.parent) as temp:
            path = Path(temp) / "message"
            path.write_text(body)
            path.chmod(0o600)
            path.replace(self.path)
        return "250 OK"


@contextmanager
def mailbox(root: Path) -> Iterator[dict[str, str]]:
    port = free_port()
    path = root / "latest"
    secret = root / "factor.key"
    secret.write_text(pyotp.random_base32())
    secret.chmod(0o600)
    server = Controller(Letterbox(path), hostname="127.0.0.1", port=port, data_size_limit=65536)
    try:
        server.start()
        yield {
            "SPACEFIT_SMTP_HOST": "127.0.0.1",
            "SPACEFIT_CONTACT_KEY": token_urlsafe(34),
            "SPACEFIT_SMTP_TLS": "0",
            "SPACEFIT_SMTP_PORT": str(port),
        }
    finally:
        try:
            server.stop(no_assert=True)
        finally:
            secret.unlink(missing_ok=True)
            path.unlink(missing_ok=True)


def initialize(dsn: str) -> str:
    migrate(dsn)
    with closing(Database(dsn)) as db:
        seed(db)
        with db.transaction() as conn:
            row = conn.execute("SELECT id FROM people WHERE email=%s", (OWNER,)).fetchone()
            if row:
                return str(row["id"])
            actor = uid()
            conn.execute(
                "INSERT INTO people(id,email,verified_at) VALUES(%s,%s,now())", (actor, OWNER)
            )
            create_project(conn, "north", actor, "Пример", False)
            return grant(conn, "north", OWNER, "admin")


@contextmanager
def recognition(
    env: dict[str, str],
) -> Iterator[tuple[dict[str, str], list[subprocess.Popen[bytes]]]]:
    base = env["SPACEFIT_S3_ENDPOINT"] + "/" + env["SPACEFIT_S3_BUCKET"]
    key = token_urlsafe(34)
    settings = {"SPACEFIT_ML_KEY": key}
    workers = []
    with ExitStack() as stack:
        for i, (name, version, _) in enumerate(BUILDS):
            model = MODELS / name
            record = json.loads((model / "manifest.json").read_text())
            weights = model / "weights.npz"
            if record["version"] != version or not verified(weights, record["sha256"]):
                raise ValueError(f"Проверьте хеш и версию {name}")
            port = free_port()
            url = f"http://127.0.0.1:{port}"
            child = stack.enter_context(
                process(
                    sys.executable,
                    "-m",
                    "recognition.http",
                    "--port",
                    str(port),
                    "--weights",
                    str(weights),
                    "--sha256",
                    record["sha256"],
                    env={
                        "SPACEFIT_ENV": "development",
                        "SPACEFIT_ML_S3_BASE": base,
                        "SPACEFIT_ML_KEY": key,
                    },
                )
            )
            wait_ready(child, url + "/health/ready", service=f"распознавание {version}")
            prefix = "SPACEFIT_ML_" if i == 0 else "SPACEFIT_ML_CANDIDATE_"
            settings[prefix + "URL"] = url
            settings[prefix + "VERSION"] = version
            settings[prefix + "SHA256"] = record["sha256"]
            workers.append(child)
        yield settings, workers


@contextmanager
def application(
    root: Path, port: int
) -> Iterator[tuple[dict[str, str], list[subprocess.Popen[bytes]]]]:
    if not Path("web/dist/index.html").is_file():
        raise FileNotFoundError("Сначала выполните python -m scripts.lab prepare")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise ValueError("Для локального каталога требуются права 0700")
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        origin = f"http://127.0.0.1:{port}"
        with postgres(root) as dsn, storage(root) as s3, mailbox(root) as smtp:
            actor = initialize(dsn)
            env = {
                "SPACEFIT_DATABASE_URL": dsn,
                "SPACEFIT_ENV": "development",
                "SPACEFIT_ORG": "north",
                "SPACEFIT_ORIGIN": origin,
                "SPACEFIT_WORKERS": "4",
                **s3,
                **smtp,
            }
            with recognition(env) as (ml, children):
                env.update({k: v for k, v in ml.items() if k != "SPACEFIT_ML_KEY"})
                factor = json.dumps({"north/" + actor: (root / "factor.key").read_text()})
                with (
                    process(
                        sys.executable,
                        "-m",
                        "spacefit.cli",
                        "worker",
                        env={**env, "SPACEFIT_ML_KEY": ml["SPACEFIT_ML_KEY"]},
                    ) as worker,
                    api({**env, "SPACEFIT_TOTP_KEYS": factor}, port) as site,
                ):
                    if worker.poll() is not None:
                        raise RuntimeError("Обработчик не запустился")
                    yield env, [site, worker, *children]


def check(root: Path, port: int, browser: bool) -> None:
    with application(root, port) as (env, _):
        smoke(env["SPACEFIT_ORIGIN"])
        if browser:
            env.update(
                SPACEFIT_TEST_DSN=env["SPACEFIT_DATABASE_URL"],
                SPACEFIT_BROWSER_BUCKET="spacefit-test",
            )
            command = ["npm", "test"]
            if os.getenv("GITHUB_ACTIONS") == "true":
                command.extend(("--", "--reporter=list,./tests/ci.ts"))
            subprocess.run(command, cwd="web", env={**environment(), **env}, check=True)


def server_checks(root: Path) -> None:
    with postgres(root) as dsn, storage(root) as s3:
        env = {
            **environment(),
            **s3,
            "SPACEFIT_S3_BUCKET": "spacefit-test",
            "SPACEFIT_TEST_DSN": dsn,
        }
        if os.getenv("GITHUB_ACTIONS") == "true":
            env["GITHUB_ACTIONS"] = "true"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short"], env=env, check=True)


def display(action: str) -> None:
    path = ROOT / ("factor.key" if action == "factor" else "latest")
    if not path.is_file():
        raise SystemExit("Запустите стенд и запросите вход по почте")
    if action == "factor":
        print(pyotp.TOTP(path.read_text()).now())
    else:
        print(path.read_text())


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=("prepare", "run", "check", "browser", "test", "mail", "factor")
    )
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.port is not None and not 1024 <= args.port <= 65535:
        parser.error("Нужен порт от 1024 до 65535")
    os.environ.update(
        PATH=os.pathsep.join(
            (str(Path(sys.executable).parent), str(Path(".tools").resolve()), os.environ["PATH"])
        ),
        VECLIB_MAXIMUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    if args.action == "prepare":
        prepare()
    elif args.action in {"mail", "factor"}:
        display(args.action)
    elif args.action == "run":
        stop = Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        with application(ROOT, args.port or 51880) as (env, workers):
            smoke(env["SPACEFIT_ORIGIN"])
            print("SpaceFit", env["SPACEFIT_ORIGIN"], "Для остановки нажмите Ctrl+C.", flush=True)
            while not stop.wait(1):
                if any(worker.poll() is not None for worker in workers):
                    raise RuntimeError("Один из процессов стенда завершился")
    else:
        with TemporaryDirectory(prefix="sf-test-", dir="/tmp") as work:
            if args.action == "test":
                server_checks(Path(work))
            else:
                check(Path(work), args.port or free_port(), args.action == "browser")


if __name__ == "__main__":
    main()
