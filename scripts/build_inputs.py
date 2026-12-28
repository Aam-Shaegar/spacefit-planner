from hashlib import sha256
from pathlib import Path, PurePosixPath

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
    "training/*.py",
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


def revision(tree: dict[str, bytes] | None = None) -> str:
    digest = sha256()
    for pattern in INPUTS:
        if tree is None:
            names = sorted(path.relative_to(ROOT).as_posix() for path in ROOT.glob(pattern))
        else:
            names = sorted(
                name
                for name in tree
                if name.count("/") == pattern.count("/") and PurePosixPath(name).match(pattern)
            )
        if not names:
            raise ValueError("Отсутствуют исходники для сборки " + pattern)
        for name in names:
            digest.update(name.encode())
            data = (ROOT / name).read_bytes() if tree is None else tree[name]
            digest.update(sha256(data).digest())
    return digest.hexdigest()[:20]
