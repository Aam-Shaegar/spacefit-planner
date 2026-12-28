import argparse
import subprocess
import sys
from contextlib import ExitStack
from ipaddress import IPv4Network
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep, time

import httpx
import pyotp

from scripts.company import credentials, demo_sign_in, deploy, load, verify
from scripts.company_stack import ROOT, Stack
from scripts.install_config import read_profile

API = "/api/v1"


def activate_admin(client: httpx.Client, stack: Stack, second: Stack) -> None:
    if not stack.local or not second.local or stack.root == second.root:
        raise ValueError("Нужны два новых демонстрационных профиля")
    prefix = stack.app.origin + API
    other = second.app.origin + API
    first = credentials(stack)
    url = demo_sign_in(stack)
    link = {"token": url.split("#login=")[1]}
    assert client.post(other + "/auth/verify", json=link).status_code == 401
    profile = client.post(prefix + "/auth/verify", json=link).raise_for_status().json()
    assert profile["org"] == stack.app.org and profile["staffInvited"] and not profile["role"]
    assert client.get(prefix + "/admin").status_code == 403
    wrong = {"code": credentials(second)["code"]}
    assert client.post(prefix + "/auth/register", json=wrong).status_code == 403
    details = (
        client.post(prefix + "/auth/register", json={"code": first["code"]})
        .raise_for_status()
        .json()
    )
    if time() % 30 > 27:
        sleep(30.1 - time() % 30)
    confirm = {"id": details["id"], "code": pyotp.TOTP(details["seed"]).now()}
    client.post(prefix + "/auth/register/confirm", json=confirm).raise_for_status()
    assert client.post(prefix + "/auth/register/confirm", json=confirm).status_code == 403
    company = client.get(prefix + "/admin/setup").raise_for_status().json()
    assert company["available"] == 0 and not company["recognition"]
    assert company["profile"]["organization"]["name"] == stack.app.name
    assert client.get(other + "/admin/setup").status_code == 403
    assert all(not path.is_symlink() for path in stack.root.iterdir())


def check(first: Stack, second: Stack) -> None:
    with httpx.Client(timeout=12, trust_env=False) as client:
        for stack in (first, second):
            profile = client.post(stack.app.origin + API + "/session").raise_for_status().json()
            assert profile["org"] == stack.app.org
            assert not profile["role"] and not profile["recognitionEnabled"]
            site = profile["site"]
            assert site["brand"]["title"] == stack.app.name
            if stack is second:
                assert site["city"] == "Казань" and site["widthMm"] == 850
                logo = client.get(
                    stack.app.origin + API + "/brand/" + stack.app.org + "/" + site["brand"]["logo"]
                ).raise_for_status()
                assert logo.headers["content-type"] == "image/png"
                furniture = (
                    client.get(stack.app.origin + API + "/workspace")
                    .raise_for_status()
                    .json()["furniture"][0]
                )
                assert [item["kind"] for item in furniture["items"]] == ["sofa", "desk", "closet"]
            else:
                assert not site["brand"]["logo"]
        assert len(client.cookies) == 2
        activate_admin(client, first, second)
        response = client.post(second.app.origin + API + "/session").raise_for_status().json()
        assert response["org"] == second.app.org and not response["role"]
        assert client.get(first.app.origin + API + "/admin/setup").status_code == 200
        assert (
            client.post(
                second.app.origin + API + "/session", params={"organization": first.app.org}
            ).status_code
            == 404
        )
        assert client.get(first.app.origin + API + "/admin/setup").status_code == 200
        assert verify(first)["activated"] and not verify(second)["activated"]
        assert not (first.root / "first.json").exists() and (second.root / "first.json").exists()
        print("Почта, код, второй фактор, две сессии и разделение организаций проверены")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--subnet", type=IPv4Network)
    args = parser.parse_args()
    network = args.subnet
    if network and network.prefixlen != 27:
        parser.error("Для двух демонстраций нужен отдельный диапазон IPv4 /27")
    base = ROOT / ".local"
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=base) as folder, ExitStack() as stack:
        root = Path(folder)
        installations = []
        for index, slug in enumerate(("river", "cliff")):
            command = [
                sys.executable,
                "-m",
                "scripts.company",
                "--home",
                str(root),
                "showcase" if index else "demo",
                slug,
                "--name",
                "Стенд " + slug,
                "--no-open",
            ]
            if network:
                command.extend(["--subnet", str(list(network.subnets())[index])])
            try:
                subprocess.run(command, check=True)
            finally:
                if (root / slug / "profile.json").is_file() and read_profile(
                    root, slug
                ).mode == "development":
                    stack.callback(load(root, slug).compose, "down", "--volumes")
            installation = load(root, slug)
            report = verify(installation)
            assert (
                report["units"] == (12 if index else 0)
                and report["pending"]
                and not report["activated"]
            )
            if index:
                repeated = installation.showcase()
                assert repeated == {
                    "status": "ready",
                    "available": 9,
                    "published": 3,
                    "complexes": 1,
                    "stale": 0,
                }
                print("Повторная установка сохранила вымышленный каталог")
            installations.append(installation)
        assert installations[0].app.port != installations[1].app.port
        check(*installations)
        latest = deploy(installations[0])
        assert latest["activated"] and latest["migrations"] == []
        print("Повторная установка сохранила администратора и данные")


if __name__ == "__main__":
    main()
