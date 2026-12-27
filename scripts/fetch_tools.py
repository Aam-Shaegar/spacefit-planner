import argparse
import os
import platform
import shutil
import subprocess
import tarfile
import zipfile
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

BINARIES = {
    ("Darwin", "arm64"): (
        "f8a11796fca19cf93e8f2ea9975c63ce976b48975af3f3ccf734441479eac292",
        "4df1e454ac5385da12332df159e74c1c834cd59aac80dc084d0dcac3a9ce4876",
    ),
    ("Darwin", "amd64"): (
        "e87e6578a46f1f4fc6c47f06cc998b738c6ef4499ead8409f1a85fef63386213",
        "1e85787809b37cd1917f67029f47f47ee9c9940545beb1f60e08ee5feac3fade",
    ),
    ("Linux", "arm64"): (
        "3eef4b7ed3f71f9d8c37ab63939caafb35f61441819bb91c53b4ce5c1181c698",
        "2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436",
    ),
    ("Linux", "amd64"): (
        "76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31",
        "63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd",
    ),
}


def verified(path: Path, expected: str) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest() == expected


def fetch(root: Path, url: str, expected: str) -> Path:
    target = root / url.rsplit("/", 1)[1]
    if verified(target, expected):
        return target
    with TemporaryDirectory(dir=root) as work:
        result = Path(work) / "payload"
        subprocess.run(
            [
                "curl",
                "-q",
                "--fail",
                "--location",
                "--silent",
                "--show-error",
                "--proto",
                "=https",
                "--connect-timeout",
                "15",
                "--max-time",
                "240",
                "--retry",
                "2",
                "-o",
                str(result),
                url,
            ],
            check=True,
        )
        if not verified(result, expected):
            raise ValueError(f"Контрольная сумма {target.name} не совпала")
        result.replace(target)
    return target


def install(root: Path) -> None:
    system = platform.system()
    cpu = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
    if (system, cpu) not in BINARIES:
        raise ValueError("Для этого процессора установите rclone и age отдельно")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    sync, seal = BINARIES[system, cpu]
    name = "rclone-v1.76.1-" + ("osx" if system == "Darwin" else "linux") + "-" + cpu
    tools = fetch(root, "https://downloads.rclone.org/v1.76.1/" + name + ".zip", sync)
    keyring = fetch(
        root,
        "https://github.com/FiloSottile/age/releases/download/v1.4.0/age-v1.4.0-"
        + system.lower()
        + "-"
        + cpu
        + ".tar.gz",
        seal,
    )
    with TemporaryDirectory(dir=root) as work:
        folder = Path(work)
        with (
            zipfile.ZipFile(tools) as archive,
            archive.open(name + "/rclone") as src,
            (folder / "rclone").open("xb") as dst,
        ):
            shutil.copyfileobj(src, dst)
        with tarfile.open(keyring, "r:gz") as package:
            for tool in ("age", "age-keygen"):
                stream = package.extractfile("age/" + tool)
                if not stream:
                    raise ValueError(f"Не найден файл {tool}")
                with stream, (folder / tool).open("xb") as target:
                    shutil.copyfileobj(stream, target)
        for binary in folder.iterdir():
            binary.chmod(0o700)
            binary.replace(root / binary.name)
    print("rclone 1.76.1, age 1.4.0", system, cpu)


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cli.add_argument("--target", type=Path, default=Path(".tools"))
    install(cli.parse_args().target)
