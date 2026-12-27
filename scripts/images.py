import argparse
import io
import json
import os
import re
import tarfile
import tomllib
import traceback
from email.parser import BytesHeaderParser
from hashlib import file_digest, sha256
from pathlib import Path, PurePosixPath
from typing import IO

from scripts.guard import SENSITIVE, git, inspect

ENVIRONMENT = {
    "PATH",
    "LANG",
    "GPG_KEY",
    "PYTHON_VERSION",
    "PYTHON_SHA256",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONUNBUFFERED",
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
}
SHARED = {
    "spacefit/__init__.py",
    "spacefit/runtime.py",
    "spacefit/adapters/__init__.py",
    "spacefit/adapters/inspector.py",
    "spacefit/adapters/inspect_file.py",
    "spacefit/service/__init__.py",
    "spacefit/service/errors.py",
}
CONTROL = {"pyproject.toml", "uv.lock"}
SUSPECT = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|\.git|\.aws|\.ssh|\.local|\.codex|\.cache|\.idea|\.DS_Store|test-results|node_modules|\.vscode|\.wh\..*)(/|$)|\.(?:age|agekey|bundle|pfx|key|npz|ckpt|onnx|npy|pt|pth\.tar|p12|pkl|log|tar|dump|db|env|zip|safetensors)$",
    re.I,
)


def file(archive: tarfile.TarFile, member: tarfile.TarInfo | str) -> IO[bytes]:
    entry = archive.getmember(member) if isinstance(member, str) else member
    if not entry.isfile():
        raise ValueError("Ожидается обычный файл в архиве")
    stream = archive.extractfile(entry)
    if stream is None:
        raise ValueError("Не удалось прочитать файл")
    return stream


def checksum(source: IO[bytes]) -> str:
    digest = sha256()
    while chunk := source.read(1024**2):
        digest.update(chunk)
    return digest.hexdigest()


def git_files(revision: str) -> dict[str, bytes]:
    content = git("archive", "--format=tar", revision)
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        return {entry.name: file(archive, entry).read() for entry in archive if entry.isfile()}


def allowed(component: str, path: str) -> bool:
    if component == "web":
        return False
    if path in CONTROL:
        return True
    if component == "api":
        return path.startswith(("spacefit/", "migrations/"))
    if path in SHARED or path.startswith(("spacefit/domain/", "recognition/")):
        return True
    return component == "train" and (
        path.startswith("training/") or path == "spacefit/service/scale.py"
    )


def application_files(component: str, tree: dict[str, bytes], web: Path) -> dict[str, str]:
    if component != "web":
        return {
            "app/" + name: sha256(data).hexdigest()
            for name, data in tree.items()
            if allowed(component, name)
        }
    files = {}
    for path in web.rglob("*"):
        if path.is_symlink():
            raise ValueError("В сборке сайта обнаружена ссылка")
        if not path.is_file():
            continue
        name = path.relative_to(web).as_posix()
        if name not in {
            "index.html",
            "third-party.txt",
            "mark.svg",
            "embed.js",
        } and not re.fullmatch(r"assets/[\w.-]+\.(?:woff2|js|css)", name):
            raise ValueError("Лишний файл сайта")
        raw = path.read_bytes()
        if path.suffix != ".woff2" and SENSITIVE.search(raw.decode()):
            raise ValueError("Закрытые сведения в сборке сайта")
        files["release/" + name] = sha256(raw).hexdigest()
    for name in ("index.html", "third-party.txt", "mark.svg", "embed.js"):
        if "release/" + name not in files:
            raise ValueError("Неполная сборка сайта")
    for name in ("mark.svg", "embed.js"):
        if files["release/" + name] != sha256(tree["web/public/" + name]).hexdigest():
            raise ValueError(f"{name} отличается от Git")
    return files


def dependency(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def guard_name(entry: tarfile.TarInfo) -> None:
    name = entry.name
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or not name.isprintable():
        raise ValueError("Некорректный путь в слое")
    if not SUSPECT.search(name):
        return
    if name.startswith("var/log/") and name.endswith(".log"):
        return
    if (
        re.fullmatch(
            r"app/\.venv/lib/python3\.12/site-packages/numpy/(?:_core|lib)/tests/data/[\w.-]+\.(?:npy|npz|pkl)",
            name,
        )
        and entry.size <= 1024
    ):
        return
    if name.rsplit("/", 1)[-1].startswith(".wh.") and not name.startswith(("app/", "release/")):
        return
    raise ValueError(f"Запрещённое содержимое слоя {name}")


def layer_content(source: IO[bytes]) -> tuple[dict[str, str], set[tuple[str, str]], int]:
    files = {}
    packages = set()
    count = 0
    with tarfile.open(fileobj=source, mode="r|*") as layer:
        for entry in layer:
            guard_name(entry)
            name = entry.name
            own = name.startswith(("app/", "release/")) and not name.startswith("app/.venv/")
            if own and not entry.isdir() and not entry.isfile():
                raise ValueError("Ссылка внутри прикладного кода")
            if not entry.isfile():
                continue
            count += 1
            if own:
                if entry.size > 2_000_000 or name in files:
                    raise ValueError(f"Неожиданная запись {name}")
                data = file(layer, entry).read()
                if name.startswith("app/"):
                    inspect(name.removeprefix("app/"), data)
                files[name] = sha256(data).hexdigest()
            elif name.startswith("app/.venv/") and name.endswith(".dist-info/METADATA"):
                meta = BytesHeaderParser().parsebytes(file(layer, entry).read(65536))
                packages.add((dependency(str(meta["Name"])), str(meta["Version"])))
            elif name.endswith((".pem", ".crt", ".log")):
                data = file(layer, entry).read()
                if SENSITIVE.search(data.decode(errors="replace")):
                    raise ValueError("Риск раскрытия в системном журнале или сертификате")
    return files, packages, count


def validate_config(config: dict) -> None:
    options = config["config"]
    if options["User"] != "10001:10001" or SENSITIVE.search(json.dumps(config)):
        raise ValueError("Проверьте пользователя и метаданные образа")
    keys = {line.partition("=")[0] for line in options.get("Env", [])}
    if keys - ENVIRONMENT:
        raise ValueError("Неизвестная переменная сборки")


def legacy_layer(value: dict) -> bool:
    return bool(
        value.get("os") == "linux"
        and re.fullmatch(r"[a-f0-9]{64}", str(value.get("id")))
        and ("parent" not in value or re.fullmatch(r"[a-f0-9]{64}", str(value["parent"])))
        and isinstance(value.get("created"), str)
        and not value.keys()
        - {
            "id",
            "parent",
            "created",
            "os",
            "architecture",
            "container_config",
            "config",
            "docker_version",
            "comment",
            "container",
            "author",
            "variant",
        }
    )


def check_metadata(
    bundle: tarfile.TarFile, layer_names: set[str], legacy: dict[str, dict[str, str]] | None = None
) -> None:
    for entry in bundle.getmembers():
        if not entry.isfile() or entry.name in layer_names:
            continue
        if entry.size > 2_000_000:
            raise ValueError("Неучтённый объект сборки")
        text = file(bundle, entry).read().decode()
        value = json.loads(text)
        if SENSITIVE.search(text):
            raise ValueError("Закрытые сведения в описании сборки")
        if entry.name == "repositories" and value != legacy:
            raise ValueError("Устаревший указатель образа расходится с манифестом")
        if entry.name.startswith("blobs/") and not (
            isinstance(value, dict)
            and (
                value.get("mediaType")
                in {
                    "application/vnd.oci.image.index.v1+json",
                    "application/vnd.oci.image.manifest.v1+json",
                    "application/vnd.docker.distribution.manifest.v2+json",
                }
                or "predicateType" in value
                or legacy is not None
                and legacy_layer(value)
                or "architecture" in value
                and "config" in value
            )
        ):
            raise ValueError("Неизвестный объект OCI")


def check_bundle(source: Path, revision: str, web: Path) -> dict:
    commit = (
        git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()
    )
    tree = git_files(commit)
    locked = {
        (dependency(item["name"]), item["version"])
        for item in tomllib.loads(tree["uv.lock"].decode())["package"]
    }
    results: dict[str, dict] = {}
    layers = {}
    references: dict[str, dict[str, str]] = {}
    with tarfile.open(source) as bundle:
        names = set()
        for item in bundle:
            if item.name in names or not (item.isfile() or item.isdir()):
                raise ValueError("Неожиданный объект контейнерного архива")
            names.add(item.name)
            if item.isfile() and item.name.startswith("blobs/sha256/"):
                digest = checksum(file(bundle, item))
                if item.name != "blobs/sha256/" + digest:
                    raise ValueError("Контрольная сумма объекта не совпала")
            elif item.isfile() and item.name not in {
                "manifest.json",
                "index.json",
                "oci-layout",
                "repositories",
            }:
                raise ValueError("Требуется формат архива Docker с объектами OCI")
        for record in json.load(file(bundle, "manifest.json")):
            tags = record.get("RepoTags") or []
            if len(tags) != 1 or not (
                match := re.fullmatch(r"spacefit-(api|train|ml|web):[a-zA-Z0-9._-]+", tags[0])
            ):
                raise ValueError("Ожидается один тег сборки SpaceFit на каждый образ")
            label = match[1]
            repository, tag = tags[0].split(":")
            references[repository] = {tag: record["Layers"][-1].split("/")[-1]}
            if label in results:
                raise ValueError("Две сборки одного компонента")
            config = json.load(file(bundle, record["Config"]))
            validate_config(config)
            actual: dict[str, str] = {}
            packages: set[tuple[str, str]] = set()
            count = 0
            for key in record["Layers"]:
                if key not in layers:
                    layers[key] = layer_content(file(bundle, key))
                captured, installed, total = layers[key]
                if actual.keys() & captured.keys():
                    raise ValueError("Повторная запись прикладного кода в другом слое")
                actual.update(captured)
                packages.update(installed)
                count += total
            required = application_files(label, tree, web)
            if actual != required:
                different = sorted(
                    name
                    for name in actual.keys() | required.keys()
                    if actual.get(name) != required.get(name)
                )
                raise ValueError(
                    f"Сборка {label} расходится с исходниками или сайтом {different[:4]}"
                )
            if packages - locked or (label != "web" and not packages):
                raise ValueError(f"Состав библиотек {label} расходится с uv.lock")
            results[label] = {
                "tag": tags[0],
                "architecture": config["architecture"],
                "configuration": record["Config"].split("/")[-1],
                "layers": len(record["Layers"]),
                "files": count,
                "applicationFiles": len(actual),
                "python": dict(sorted(packages)),
            }
        check_metadata(bundle, set(layers), references if "repositories" in names else None)
    if set(results) != {"api", "ml", "train", "web"}:
        raise ValueError("Нужны образы api, ml, train и web")
    with source.open("rb") as handle:
        return {
            "commit": commit,
            "sha256": file_digest(handle, "sha256").hexdigest(),
            "distinctLayers": len(layers),
            "images": results,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--web", type=Path, default=Path("web/dist"))
    args = parser.parse_args()
    try:
        report = check_bundle(args.archive, args.revision, args.web)
    except Exception as error:
        if os.getenv("GITHUB_ACTIONS") == "true":
            frames = traceback.extract_tb(error.__traceback__)
            lines = [str(frame.lineno) for frame in frames if frame.filename == __file__]
            print(
                f"::error file=scripts/images.py,line={lines[-1]}::{type(error).__name__} {'/'.join(lines)}"
            )
        raise
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
