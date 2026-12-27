import ast
import io
import re
import subprocess
import sys
import tokenize
import zipfile
from pathlib import Path, PurePosixPath

BLOCKED = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|\.venv\w*|\.local|\.tools|\.git|\.idea|\.vscode|"
    r"\.DS_Store|__pycache__|node_modules|coverage|dist|build|private|data|"
    r"\.codex|\.aws|\.ssh|\.cache|\.mypy_cache|\.pytest_cache|\.ruff_cache|\.coverage|tmp|"
    r"test-results|playwright-report|keys|certs|checkpoints?|target|"
    r"reports?|backups?|artifacts?|weights?|uploads?|dumps?|secrets?)(/|$)|"
    r"\.(?:exe|db|sqlite|pem|key|crt|p12|log|tmp|dump|age|agekey|bundle|bak|bin|pt|pth|np[yz]|"
    r"pfx|jks|der|p8|cer|tgz|rar|zst|bz2|xz|arrow|sqlite3|joblib|pkl|parquet|onnx|safetensors|ckpt|png|jpe?g|pdf|zip|7z|tar|gz|pyc)$",
    re.I,
)
SENSITIVE = re.compile(
    r"AGE-SECRET-KEY-[A-Z0-9-]{25,}|-----BEGIN [\w ]*PRIVATE KEY|(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{22,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|sk-(?:live-|proj-)?[\w-]{25,}"
    r"|(?:postgres(?:ql)?|https?)://[^/\s:@]+:[^/\s@]+@"
    r"|(?:password|api[_-]?key|secret[_-]?key|token)\s*[:=]\s*['\"][a-zA-Z0-9_+/=-]{16,}['\"]"
    r"|(?:#login=|#share=|X-Amz-Signature=|Bearer[ \t]+)[\w./+=-]{24,}"
    r"|/Users/[a-zA-Z0-9._-]+/|/(?:share|invite)/[a-zA-Z0-9_-]{22,}",
    re.I,
)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def inspect(name: str, data: bytes) -> None:
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or ".." in path.parts
        or "\\" in name
        or str(path) != name
        or not path.parts
        or not name.isprintable()
    ):
        raise ValueError(f"Недопустимый путь {name}")
    if name != ".env.example" and BLOCKED.search(name):
        raise ValueError(f"Закрытый файл {name}")
    if name.endswith(".csv") and path.parent != PurePosixPath("examples"):
        raise ValueError(f"Таблица вне примеров {name}")
    if len(data) > 2_000_000 or b"\0" in data:
        raise ValueError(f"Двоичный или крупный файл {name}")
    text = data.decode()
    if SENSITIVE.search(text):
        raise ValueError(f"Риск раскрытия данных в {name}")
    if name == ".env.example" and any(
        not re.fullmatch(r"[A-Z_0-9]+=(?:demo)?", line) for line in text.splitlines()
    ):
        raise ValueError("Шаблон содержит значения")
    if name.endswith(".py"):
        tree = ast.parse(text, filename=name)
        tokens = tokenize.tokenize(io.BytesIO(data).readline)
        if any(t.type == tokenize.COMMENT for t in tokens) or any(
            isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and ast.get_docstring(n) is not None
            for n in ast.walk(tree)
        ):
            raise ValueError(f"Комментарий в {name}")
    if name.endswith((".html", ".svg")) and "<!--" in text:
        raise ValueError(f"Комментарий в {name}")
    marker = None
    if name.endswith(".sql"):
        marker = r"--|/\*"
    elif name.endswith(".css"):
        marker = r"/\*"
    elif name.endswith((".yml", ".yaml", ".toml", ".sh")) or path.name in {
        "Dockerfile",
        ".gitignore",
        ".dockerignore",
        ".gitattributes",
        "pre-commit",
    }:
        if path.name == "pre-commit":
            text = text.removeprefix("#!/bin/sh\n")
        marker = r"(?<!\S)#"
    if marker:
        literals = r"""'(?:''|\\.|[^'\\])*'|"(?:""|\\.|[^"\\])*["]"""
        if re.search(marker, re.sub(literals, "VALUE", text)):
            raise ValueError(f"Комментарий в {name}")


def check_references() -> None:
    for row in git(
        "for-each-ref", "--format=%(refname)%00%(objecttype)%00%(objectname)"
    ).splitlines():
        name, kind, oid = row.decode().split("\0")
        if SENSITIVE.search(name):
            raise ValueError("Закрытые данные в названии ссылки")
        if not name.startswith("refs/tags/"):
            continue
        while kind == "tag":
            tag = git("cat-file", "tag", oid).decode()
            if SENSITIVE.search(tag):
                raise ValueError("Закрытые данные в описании тега")
            lines = tag.splitlines()
            oid = lines[0].removeprefix("object ")
            kind = lines[1].removeprefix("type ")
        if kind != "commit":
            raise ValueError("Тег указывает не на коммит")
    if SENSITIVE.search(git("log", "--all", "--format=%B").decode()):
        raise ValueError("Закрытые данные в сообщении коммита")


def inspect_blobs(by_oid: dict[str, set[str]]) -> None:
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as batch:
        stream = batch.stdout
        channel = batch.stdin
        if not stream or not channel:
            raise RuntimeError("Нет доступа к потоку Git")
        try:
            for oid, names in by_oid.items():
                channel.write(oid.encode() + b"\n")
                channel.flush()
                source, kind, size = stream.readline().decode().split()
                if source != oid or kind != "blob" or int(size) > 2_000_000:
                    raise ValueError(f"Недопустимый объект {oid}")
                data = stream.read(int(size))
                if len(data) != int(size) or stream.read(1) != b"\n":
                    raise ValueError(f"Неполный объект {oid}")
                for name in names:
                    inspect(name, data)
        finally:
            channel.close()
            stream.close()
        if batch.wait():
            raise RuntimeError("Прервано чтение Git")


def check_git(history: bool) -> int:
    by_oid: dict[str, set[str]] = {}
    if history:
        check_references()
    revisions = git("rev-list", "--all").decode().splitlines() if history else [""]
    for rev in revisions:
        raw = git("ls-tree", "-rz", rev) if rev else git("ls-files", "-sz")
        for entry in raw.split(b"\0"):
            if not entry:
                continue
            meta, filename = entry.decode().split("\t", 1)
            mode, kind, value = meta.split()
            oid = value if rev else kind
            if mode not in {"100644", "100755"} or not rev and value != "0":
                raise ValueError(f"Ссылка, конфликт либо вложенный репозиторий {filename}")
            by_oid.setdefault(oid, set()).add(filename)
    inspect_blobs(by_oid)
    return sum(map(len, by_oid.values()))


def archive(path: Path) -> int:
    seen = set()
    with zipfile.ZipFile(path) as source:
        for entry in source.infolist():
            name = entry.filename.removesuffix("/")
            if (
                name in seen
                or entry.file_size > 2_000_000
                or entry.external_attr >> 28 not in {0, 4, 8}
            ):
                raise ValueError("Некорректный элемент архива")
            seen.add(name)
            inspect(name, b"" if entry.is_dir() else source.read(entry))
    return len(seen)


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["index" | "history" as scope]:
            count = check_git(scope == "history")
        case ["archive", filename]:
            count = archive(Path(filename))
        case _:
            sys.exit("guard.py index | history | archive FILE.zip")
    print(f"Проверено объектов: {count}")
