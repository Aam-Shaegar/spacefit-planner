import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory

import httpx
import psycopg
from psycopg.conninfo import make_conninfo


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def environment() -> dict[str, str]:
    keys = ("PATH", "HOME", "LANG", "TMPDIR", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
    return {name: os.environ[name] for name in keys if name in os.environ}


@contextmanager
def process(
    *command: str,
    env: dict[str, str],
    cwd: Path | None = None,
    quiet: bool = False,
) -> Iterator[subprocess.Popen[bytes]]:
    child = subprocess.Popen(
        command,
        cwd=cwd,
        env={**environment(), **env},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if quiet else None,
        stderr=subprocess.DEVNULL if quiet else None,
    )
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(5)


def wait_ready(
    child: subprocess.Popen[bytes],
    url: str,
    expected: tuple[int, ...] = (200,),
    *,
    service: str,
) -> None:
    limit = 120
    start = time.monotonic()
    reported = False
    last = "нет ответа"
    with httpx.Client(timeout=1, trust_env=False) as client:
        while True:
            status = child.poll()
            if status is not None:
                raise RuntimeError(f"{service} завершил работу при запуске, код {status}")
            elapsed = time.monotonic() - start
            if elapsed >= limit:
                raise RuntimeError(f"{service} не готов за {limit} с. Последняя проверка — {last}")
            if elapsed >= 10 and not reported:
                print(f"Ожидаю запуск службы {service} до {limit} с.", file=sys.stderr, flush=True)
                reported = True
            try:
                code = client.get(url).status_code
            except httpx.HTTPError as error:
                last = type(error).__name__
            else:
                if code in expected:
                    return
                last = f"HTTP {code}"
            time.sleep(0.5 if reported else 0.08)


@contextmanager
def postgres(root: Path) -> Iterator[str]:
    root = root.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = root / "pgdata"
    if not (data / "PG_VERSION").exists():
        subprocess.run(
            [
                "initdb",
                "-D",
                str(data),
                "-U",
                "spacefit",
                "--no-locale",
                "-E",
                "UTF8",
                "--auth-local=trust",
                "--auth-host=reject",
            ],
            env=environment(),
            check=True,
            stdout=subprocess.DEVNULL,
        )
    command = ["pg_ctl", "-D", str(data), "-w"]
    with TemporaryDirectory(prefix="sfpg-", dir="/tmp") as directory:
        config = f"-h '' -p 5432 -k {directory} -c shared_buffers=32MB -c fsync=on"
        subprocess.run(
            [*command, "-l", str(root / "postgres.log"), "-o", config, "start"],
            env=environment(),
            stdout=subprocess.DEVNULL,
            check=True,
        )
        try:
            dsn = make_conninfo(host=directory, port=5432, user="spacefit", dbname="postgres")
            with psycopg.connect(dsn, autocommit=True) as conn:
                if not conn.execute("SELECT 1 FROM pg_database WHERE datname='planner'").fetchone():
                    conn.execute("CREATE DATABASE planner")
            yield make_conninfo(dsn, dbname="planner")
        finally:
            subprocess.run(
                [*command, "-m", "fast", "stop"],
                env=environment(),
                stdout=subprocess.DEVNULL,
                check=True,
            )


@contextmanager
def storage(root: Path, port: int = 0) -> Iterator[dict[str, str]]:
    folder = root.resolve() / "buckets"
    for bucket in ("spacefit-dev", "spacefit-test"):
        (folder / bucket).mkdir(parents=True, mode=0o700, exist_ok=True)
    host = f"127.0.0.1:{port or free_port()}"
    access, secret = token_urlsafe(16), token_urlsafe(36)
    settings = {
        "SPACEFIT_S3_ENDPOINT": "http://" + host,
        "SPACEFIT_S3_BUCKET": "spacefit-dev",
        "SPACEFIT_S3_ACCESS": access,
        "SPACEFIT_S3_SECRET": secret,
    }
    with process(
        "rclone",
        "serve",
        "s3",
        str(folder),
        "--addr",
        host,
        "--config",
        os.devnull,
        "--log-level",
        "ERROR",
        env={"RCLONE_AUTH_KEY": f'"{access},{secret}"'},
    ) as child:
        wait_ready(child, settings["SPACEFIT_S3_ENDPOINT"] + "/", (403, 400, 401), service="S3")
        yield settings


@contextmanager
def api(
    env: dict[str, str], port: int, cwd: Path | None = None
) -> Iterator[subprocess.Popen[bytes]]:
    with process(
        sys.executable,
        "-m",
        "spacefit.cli",
        "api",
        "--port",
        str(port),
        env=env,
        cwd=cwd,
    ) as child:
        wait_ready(child, env["SPACEFIT_ORIGIN"] + "/health/ready", service="API")
        yield child
