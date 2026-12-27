import argparse
import json
import os
import subprocess
import time
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

import httpx
from psycopg.conninfo import make_conninfo

from scripts.fetch_tools import verified
from scripts.lab import BUILDS
from scripts.local import environment
from scripts.smoke import smoke

ROOT = Path(".local/stack").resolve()
SECRETS = ROOT / "access"
REGISTRY = ROOT / "models"
PROJECT = "spacefit_lab_" + sha256(str(ROOT).encode()).hexdigest()[:10]


def docker(*command: str, env: dict[str, str] | None = None, capture: bool = False) -> str:
    output = subprocess.run(
        ["docker", *command],
        env={**environment(), **(env or {})},
        text=True,
        stdout=subprocess.PIPE if capture else None,
        check=True,
    )
    return output.stdout.strip() if capture else ""


def build() -> None:
    for label in ("api", "train", "ml", "web", "storage"):
        docker(
            "build",
            "--file",
            "deploy/Dockerfile",
            "--target",
            label,
            "--tag",
            f"spacefit-{label}:lab",
            ".",
        )


def train() -> None:
    REGISTRY.mkdir(mode=0o700, parents=True, exist_ok=True)
    base = (
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,size=128m",
        "--cap-drop",
        "ALL",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--volume",
        f"{REGISTRY}:/registry",
    )
    for folder, version, options in BUILDS:
        target = "/registry/" + folder
        if not (REGISTRY / folder).exists():
            docker(
                *base,
                "spacefit-train:lab",
                target,
                "--groups",
                "48",
                "--version",
                version,
                *options,
            )
        if not (REGISTRY / folder / "validation.json").exists():
            docker(
                *base,
                "--entrypoint",
                "python",
                "spacefit-train:lab",
                "-m",
                "training.evaluate",
                target,
            )
        (REGISTRY / folder / "weights.npz").chmod(0o444)


def credentials() -> None:
    if SECRETS.exists():
        if SECRETS.is_symlink() or SECRETS.stat().st_mode & 0o077:
            raise ValueError("Закройте доступ к каталогу ключей")
        return
    SECRETS.mkdir(mode=0o700, parents=True)
    admin, runtime, reader, access, secret, api_key = (token_urlsafe(34) for _ in range(6))

    def connection(user: str, password: str) -> dict[str, str]:
        return {
            "SPACEFIT_DATABASE_URL": make_conninfo(
                host="db", port=5432, dbname="planner", user=user, password=password
            )
        }

    owner = connection("owner", admin)
    app = connection("sf_runtime", runtime)
    store = {"SPACEFIT_S3_ACCESS": access, "SPACEFIT_S3_SECRET": secret}
    ml = {"SPACEFIT_ML_KEY": api_key}
    entries = {
        "owner.json": owner,
        "grants.json": {
            **owner,
            "SPACEFIT_RUNTIME_PASSWORD": runtime,
            "SPACEFIT_READER_PASSWORD": reader,
        },
        "api.json": {**app, **store},
        "worker.json": {**app, **store, **ml},
        "management.json": app,
        "inference.json": ml,
        "postgres": admin,
        "storage": f'"{access},{secret}"',
    }
    for name, value in entries.items():
        path = SECRETS / name
        with path.open("x") as handle:
            handle.write(value if isinstance(value, str) else json.dumps(value))
        path.chmod(0o444)


def config(port: int) -> dict[str, str]:
    if not 1024 <= port <= 65533:
        raise ValueError("Нужны три последовательных порта начиная с 1024")
    web = docker("image", "inspect", "spacefit-web:lab", "--format", "{{.Id}}", capture=True)
    env = {
        "SF_ENV": "development",
        "SF_ORIGIN": f"http://127.0.0.1:{port}",
        "SF_ORG": "north",
        "SF_RUNTIME_ROLE": "sf_runtime",
        "SF_READER_ROLE": "sf_reader",
        "SF_API_PORT": str(port),
        "SF_SECRETS": str(SECRETS),
        "SF_REGISTRY": str(REGISTRY),
        "SF_WEB_SLOT": web.split(":")[1][:16],
        "SF_BUCKET_URL": "http://storage:9000",
        "SF_BUCKET": "spacefit-dev",
        "SF_API_IMAGE": "spacefit-api:lab",
        "SF_WORKER_IMAGE": "spacefit-api:lab",
        "SF_WEB_IMAGE": "spacefit-web:lab",
        "SF_ML_IMAGE": "spacefit-ml:lab",
    }
    for offset, (folder, version, _) in enumerate(BUILDS, 1):
        path = REGISTRY / folder
        record = json.loads((path / "manifest.json").read_text())
        if not verified(path / "weights.npz", record["sha256"]) or record["version"] != version:
            raise ValueError("Проверьте реестр")
        label = "ml" if offset == 1 else "candidate"
        prefix = "SF_" + label.upper() + "_"
        env["SF_BASELINE" if offset == 1 else "SF_CANDIDATE"] = folder
        env.update(
            {
                prefix + "URL": "http://" + label + ":8081",
                prefix + "VERSION": version,
                prefix + "SHA256": record["sha256"],
                prefix + "PORT": str(port + offset),
            }
        )
    return env


def compose(env: dict[str, str], *args: str) -> None:
    docker(
        "compose",
        "--project-name",
        PROJECT,
        "--env-file",
        os.devnull,
        "-f",
        "deploy/compose.yaml",
        "-f",
        "deploy/development.yaml",
        "--profile",
        "recognition",
        "--profile",
        "candidate",
        *args,
        env=env,
    )


def start(env: dict[str, str]) -> None:
    credentials()
    compose(env, "config", "--quiet")
    compose(env, "up", "--wait", "--wait-timeout", "120", "db", "storage")
    for name in ("migrate", "grants"):
        compose(env, "run", "--rm", name)
    compose(env, "run", "--rm", "migrate", "seed")
    compose(env, "up", "-d", "--wait", "--wait-timeout", "120", "api", "worker", "ml", "candidate")


def verify(env: dict[str, str]) -> None:
    origin = env["SF_ORIGIN"]
    with httpx.Client(base_url=origin, trust_env=False, timeout=12) as client:
        for label in ("ML", "CANDIDATE"):
            url = "http://127.0.0.1:" + env["SF_" + label + "_PORT"] + "/health/ready"
            ready = client.get(url).raise_for_status().json()
            assert ready["artifact"] == env["SF_" + label + "_SHA256"]
            assert ready["version"] == env["SF_" + label + "_VERSION"]
        assert "SpaceFit" in client.get("/").raise_for_status().text
        client.get("/embed.js").raise_for_status()
        client.get("/third-party.txt").raise_for_status()
        smoke(origin)
        client.post("/api/v1/session").raise_for_status()
        sample = Path(".local/examples/plan.png")
        if not sample.exists():
            from training.examples import write_examples

            write_examples(sample.parent)
        file = client.post("/api/v1/assets", content=sample.read_bytes()).raise_for_status().json()
        key = (
            client.post("/api/v1/extractions", json={"assetId": file["id"], "page": 0})
            .raise_for_status()
            .json()["id"]
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            result = client.get("/api/v1/jobs/" + key).raise_for_status().json()
            if result["state"] == "complete":
                break
            if result["state"] in {"cancelled", "failed"}:
                raise RuntimeError("Распознавание завершилось без результата")
            time.sleep(0.1)
        layer = client.get("/api/v1/extractions/" + key).raise_for_status().json()
        assert layer["version"] == env["SF_ML_VERSION"] and len(layer["rooms"]) == 1
        assert {label["text"] for label in layer["labels"]} == {"4500", "3,4"}
        client.delete("/api/v1/project").raise_for_status()
        print("SpaceFit", origin, layer["version"], "measurement required", flush=True)


def main() -> None:
    if not __debug__:
        raise RuntimeError("Не отключайте проверки Python")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("build", "train", "up", "check", "ps", "down", "start"))
    parser.add_argument("--port", default=52880, type=int)
    args = parser.parse_args()
    if args.action in {"build", "start"}:
        build()
    if args.action in {"train", "start"}:
        train()
    if args.action in {"build", "train"}:
        return
    stored = ROOT / "deployment.json"
    if args.action in {"up", "start"}:
        env = config(args.port)
        stored.write_text(json.dumps(env))
        start(env)
        verify(env)
        return
    env = json.loads(stored.read_text())
    if args.action == "check":
        verify(env)
    else:
        compose(env, args.action)


if __name__ == "__main__":
    main()
