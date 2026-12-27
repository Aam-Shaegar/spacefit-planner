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
    r"reports?|backups?|artifacts?|weights?|uploads?|dumps?|secrets?)(/|$)|"
    r"\.(?:exe|db|sqlite|pem|key|crt|p12|log|tmp|dump|age|agekey|bundle|bak|bin|pt|pth|np[yz]|"
    r"joblib|pkl|parquet|onnx|safetensors|ckpt|png|jpe?g|pdf|zip|7z|tar|gz|pyc)$",
    re.I,
)
SENSITIVE = re.compile(
    r"AGE-SECRET-KEY-[A-Z0-9-]{25,}|-----BEGIN [\w ]*PRIVATE KEY|(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{22,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|sk-(?:live-|proj-)?[\w-]{25,}"
    r"|(?:postgres(?:ql)?|https?)://[^/\s:@]+:[^/\s@]+@"
    r"|(?:password|api[_-]?key|secret[_-]?key|token)\s*[:=]\s*['\"][a-zA-Z0-9_+/=-]{16,}['\"]"
    r"|/Users/[a-zA-Z0-9._-]+/|/(?:share|invite)/[a-zA-Z0-9_-]{22,}",
    re.I,
)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def inspect(name: str, data: bytes) -> None:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name:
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
    if name.endswith((".yml", ".yaml", ".toml", ".sql", ".sh")) and re.search(
        r"^\s*(?:#|--|/\*)", text, re.M
    ):
        raise ValueError(f"Комментарий в {name}")


def check_git(history: bool) -> int:
    seen: set[tuple[str, str]] = set()
    revisions = git("rev-list", "--all").decode().splitlines() if history else [""]
    for rev in revisions:
        if rev:
            if SENSITIVE.search(git("show", "-s", "--format=%B", rev).decode()):
                raise ValueError(f"Содержимое сообщения {rev}")
            raw = git("ls-tree", "-rz", rev)
        else:
            raw = git("ls-files", "-sz")
        for entry in raw.split(b"\0"):
            if not entry:
                continue
            meta, filename = entry.decode().split("\t", 1)
            mode, kind, value = meta.split()
            oid = value if rev else kind
            if mode not in {"100644", "100755"}:
                raise ValueError(f"Ссылка либо вложенный репозиторий {filename}")
            if (filename, oid) not in seen:
                inspect(filename, git("cat-file", "blob", oid))
                seen.add((filename, oid))
    return len(seen)


def archive(path: Path) -> int:
    with zipfile.ZipFile(path) as source:
        for entry in source.infolist():
            if entry.file_size > 2_000_000 or entry.external_attr >> 28 == 10:
                raise ValueError(entry.filename)
            if not entry.is_dir():
                inspect(entry.filename, source.read(entry))
        return len(source.infolist())


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["index" | "history" as scope]:
            count = check_git(scope == "history")
        case ["archive", filename]:
            count = archive(Path(filename))
        case _:
            sys.exit("guard.py index | history | archive FILE.zip")
    print(f"Проверено объектов: {count}")
