import json
import os
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from scripts.install_config import Installation
from scripts.local import environment
from scripts.model_routes import installed

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (
    ".dockerignore",
    "pyproject.toml",
    "uv.lock",
    "deploy/Dockerfile",
    "spacefit/*.py",
    "spacefit/*/*.py",
    "migrations/*.sql",
    "recognition/*.py",
    "web/index.html",
    "web/tsconfig.json",
    "web/package*.json",
    "web/notices.mjs",
    "web/src/*.tsx",
    "web/src/*.ts",
    "web/src/*.css",
    "web/public/*.js",
    "web/public/*.svg",
    "examples/stock.csv",
)


def revision() -> str:
    digest = sha256()
    for pattern in INPUTS:
        for path in sorted(ROOT.glob(pattern)):
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:20]


def execute(
    *command: str,
    env: dict[str, str] | None = None,
    data: str | None = None,
    capture: bool = False,
    timeout: int = 180,
) -> str:
    result = subprocess.run(
        ["docker", *command],
        input=data,
        env={**environment(), **(env or {})},
        stdin=subprocess.DEVNULL if data is None else None,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        cwd=ROOT,
        timeout=timeout,
        check=True,
    )
    return result.stdout.strip() if capture else ""


def images(version: str, local: bool) -> dict[str, str]:
    targets = ["api", "web", *(["storage"] if local else [])]
    return {key: f"spacefit-{key}:c-{version}" for key in targets}


def resolve(tag: str) -> str:
    return execute("image", "ls", "--no-trunc", "--format", "{{.ID}}", tag, capture=True)


def build(version: str, local: bool, *, force: bool = False) -> dict[str, str]:
    result = {}
    for name, tag in images(version, local).items():
        image = resolve(tag)
        if not image or force:
            execute(
                "build",
                "--file",
                "deploy/Dockerfile",
                "--target",
                name,
                "--tag",
                tag,
                ".",
                timeout=1800,
            )
            image = resolve(tag)
        if not image.startswith("sha256:") or len(image) != 71:
            raise ValueError("Не удалось определить собранный образ " + name)
        result[tag] = image
    return result


@dataclass(frozen=True)
class Stack:
    app: Installation
    root: Path
    version: str

    @property
    def local(self) -> bool:
        return self.app.mode == "development"

    def parameters(self) -> dict[str, str]:
        profile = self.app
        tags = images(self.version, self.local)
        models = installed(self.root / profile.access, profile.org) if not self.local else None
        return {
            "SF_ENV": profile.mode,
            "SF_ORG": profile.org,
            "SF_ORIGIN": profile.origin,
            "SF_SECRETS": str(self.root / profile.access),
            "SF_RUNTIME_ROLE": profile.runtime,
            "SF_READER_ROLE": profile.reader,
            "SF_CUSTODIAN_ROLE": profile.custodian or "",
            "SF_API_PORT": str(profile.port),
            "SF_BUCKET_URL": profile.bucket_url,
            "SF_BUCKET": profile.bucket,
            "SF_REGION": profile.region,
            "SF_API_IMAGE": tags["api"],
            "SF_WORKER_IMAGE": tags["api"],
            "SF_WEB_IMAGE": tags["web"],
            "SF_WEB_SLOT": self.version,
            "SF_STORAGE_IMAGE": tags.get("storage", ""),
            "SF_SMTP_HOST": profile.smtp_host or "",
            "SF_SMTP_USER": profile.smtp_user,
            "SF_SMTP_PORT": str(profile.smtp_port),
            "SF_SMTP_FROM": profile.smtp_from or "spacefit@example.invalid",
            "SF_TRUSTED_PROXIES": ",".join(profile.trusted_proxies),
            "SF_WORK_KINDS": "search,export,purge,import,resync,crm"
            + (",extract" if models else ""),
            **(models.options() if models else {}),
            "SF_WORKERS": str(profile.workers),
            "SF_SUBNET": profile.subnet or "",
        }

    def compose_files(self) -> list[str]:
        files = ["-f", "deploy/compose.yaml"]
        if self.app.subnet:
            files.extend(["-f", "deploy/subnet.yaml"])
        if self.app.authority:
            files.extend(["-f", "deploy/authority.yaml"])
        if self.local:
            files.extend(["-f", "deploy/development.yaml", "-f", "deploy/preview.yaml"])
        return files

    def compose(self, *args: str, capture: bool = False, data: str | None = None) -> str:
        return execute(
            "compose",
            "--project-name",
            self.app.project,
            "--env-file",
            os.devnull,
            *self.compose_files(),
            *args,
            capture=capture,
            data=data,
            env=self.parameters(),
            timeout=300,
        )

    def commission(self, component: str) -> dict[str, Any]:
        if component in ("api", "worker"):
            command = ["exec", "-T", component, "python"]
        else:
            command = [
                "run",
                "--rm",
                "-T",
                "--entrypoint",
                "python",
                "worker" if component == "models" else component,
            ]
        command.extend(["-m", "spacefit.commission", component, "--instance", self.app.project])
        if component == "migrate" and self.app.restored:
            command.append("--existing")
        if component == "manage":
            command.extend(["--name", self.app.name])
        return json.loads(self.compose(*command, capture=True).splitlines()[-1])

    def issue(self, body: dict[str, str], recover: bool = False) -> None:
        action = "recover-admin" if recover else "first-invite"
        self.compose(
            "run",
            "--rm",
            "-T",
            "manage",
            action,
            "--org",
            self.app.org,
            data=json.dumps(body),
            capture=True,
        )

    def letter(self, address: str) -> dict[str, str]:
        if not self.local:
            raise ValueError("В рабочей установке почту получает адресат")
        return json.loads(
            self.compose(
                "exec",
                "-T",
                "api",
                "python",
                "-m",
                "spacefit.adapters.preview",
                capture=True,
                data=address + "\n",
            )
        )
