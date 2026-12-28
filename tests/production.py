import argparse
import importlib.util
import json
import re
import shutil
import subprocess
from dataclasses import replace
from ipaddress import IPv4Network
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory

from scripts.company import credentials, deploy, verify
from scripts.company_stack import ROOT, Stack, build, execute, images, revision
from scripts.connections import activate_changes, prepare, show, undo
from scripts.install_config import Customer, create, read_profile, write_private
from scripts.local import free_port
from scripts.model_routes import prepare_models
from scripts.model_routes import report as model_report
from scripts.profile_vault import seal, unseal
from tests.certificates import certificate_pair
from tests.test_connections import proposal
from tests.test_installer import customer


class Rehearsal(Stack):
    def compose_files(self) -> list[str]:
        files = [*super().compose_files(), "-f", "tests/production.yaml"]
        extra = self.root.parent.parent / "entrance.json"
        if extra.exists():
            files.extend(["-f", str(extra)])
        return files

    def parameters(self) -> dict[str, str]:
        original = (ROOT / "deploy/development.yaml").read_text()
        pg = re.search(r"image: (postgres:[^\s]+@sha256:[a-f0-9]{64})", original)
        assert pg
        return {
            **super().parameters(),
            "SF_TEST_FIXTURES": str(self.root.parent.parent / "fixture"),
            "SF_TEST_POSTGRES": pg[1],
            "SF_TEST_STORAGE": images(self.version, True)["storage"],
            "SF_TEST_READER": "spacefit-ml:t-" + self.version,
            "SF_TEST_DIGEST": json.loads(
                (self.root.parent.parent / "fixture" / "reader" / "metadata.json").read_bytes()
            )["sha256"],
        }


def server_files(root: Path, raw: dict) -> None:
    for folder, names in (
        ("database", ("db.example.org",)),
        ("objects", ("objects.example.org",)),
        ("office", ("plans.example.org", "mail.example.org")),
        ("reader", ("reader.example.org",)),
    ):
        target = root / folder
        target.mkdir(mode=0o755)
        target.chmod(0o755)
        ca, server, key = certificate_pair(names)
        with (root / "authorities.pem").open("ab") as bundle:
            bundle.write(ca)
        write_private(target / "service.crt", server.decode(), mount=True)
        write_private(target / "service.key", key.decode(), mount=True)
        if folder == "objects":
            object_authority = ca
        if folder == "office":
            write_private(target / "authority.pem", ca.decode(), mount=True)
    folder_path = next(
        (
            path
            for path in (
                ROOT / ".local" / "stack" / "models" / "v1",
                ROOT / ".local" / "models" / "v1",
            )
            if (path / "manifest.json").is_file()
        ),
        None,
    )
    if not folder_path:
        raise ValueError("Подготовьте синтетическую модель командой scripts.lab prepare")
    record = json.loads((folder_path / "manifest.json").read_bytes())
    if record.get("purpose") != "laboratory" or record.get("customerFiles") != 0:
        raise ValueError("Для теста можно использовать только синтетический набор")
    reader = root / "reader"
    write_private(reader / "authority.pem", object_authority.decode(), mount=True)
    write_private(
        reader / "metadata.json", {key: record[key] for key in ("version", "sha256")}, mount=True
    )
    write_private(reader / "settings.json", {"SPACEFIT_ML_KEY": token_urlsafe(34)}, mount=True)
    shutil.copyfile(folder_path / "weights.npz", reader / "weights.npz")
    (reader / "weights.npz").chmod(0o444)
    write_private(root / "database/admin", token_urlsafe(34), mount=True)
    store = raw["storage"]
    keys = ",".join(
        '"' + store[prefix + "access"] + "," + store[prefix + "secret"] + '"'
        for prefix in ("", "worker_")
    )
    write_private(root / "objects/storage", keys, mount=True)
    write_private(root / "office/smtp", raw["email"]["password"], mount=True)
    shutil.copyfile(ROOT / "tests/private_services.py", root / "office/private_services.py")
    (root / "office/private_services.py").chmod(0o444)
    for dependency in ("aiosmtpd", "attr", "attrs", "public"):
        spec = importlib.util.find_spec(dependency)
        assert spec and spec.origin
        shutil.copytree(
            Path(spec.origin).parent,
            root / "office/packages" / dependency,
            ignore=shutil.ignore_patterns("tests", "__pycache__"),
        )
    for path in (root / "office/packages").rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o444)
    (root / "office/packages").chmod(0o755)


def provision_database(stack: Rehearsal, raw: dict) -> None:
    db = raw["database"]
    commands = [
        "CREATE ROLE manager LOGIN PASSWORD '" + db["owner_password"] + "'",
        "CREATE ROLE catalog_api LOGIN PASSWORD '" + db["runtime_password"] + "'",
        "CREATE ROLE catalog_reports LOGIN PASSWORD '" + token_urlsafe(32) + "'",
        "CREATE DATABASE catalog OWNER manager",
    ]
    stack.compose(
        "exec",
        "-T",
        "database",
        "psql",
        "-X",
        "-q",
        "-U",
        "postgres",
        "-d",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        data=";\n".join(commands) + ";\n",
        capture=True,
    )


def connect_model(stack: Rehearsal) -> Rehearsal:
    fixture = stack.root.parent.parent / "fixture" / "reader"
    source = json.loads((fixture / "metadata.json").read_bytes())
    shared = json.loads((fixture / "settings.json").read_bytes())["SPACEFIT_ML_KEY"]
    document = {
        "org": stack.app.org,
        "primary": {"url": "https://reader.example.org:8081", **source},
        "key": shared,
    }
    wrong = stack.root.parent / "bad-version.json"
    write_private(wrong, {**document, "primary": {**document["primary"], "sha256": "0" * 64}})
    try:
        activate_changes(stack, prepare_models(stack, wrong))
    except subprocess.CalledProcessError:
        assert not model_report(stack)["primary"]
    else:
        raise AssertionError("Не обнаружено расхождение контрольной суммы")
    good = stack.root.parent / "routes.json"
    write_private(good, document)
    checked = activate_changes(stack, prepare_models(stack, good))
    assert checked["worker"]["models"] == [source["version"]]
    result = replace(stack, app=read_profile(stack.root.parent, stack.app.org))
    assert model_report(result)["primary"] == source["version"]
    assert (
        shared not in str(result.parameters())
        and shared not in (result.root / result.app.access / "api.json").read_text()
    )
    assert checked["modelUse"]["known"] == {source["version"]: source["sha256"]}
    return result


def move(stack: Rehearsal) -> Rehearsal:
    source = stack.root.parent
    vault = source.parent
    identity = vault / "test.agekey"
    key = vault / "public"
    for args in (["-o", str(identity)], ["-y", "-o", str(key), str(identity)]):
        subprocess.run(["age-keygen", *args], check=True, capture_output=True)
    path = vault / "backup.age"
    receipt = seal(replace(stack, app=read_profile(source, stack.app.org)), path, key)
    new_home = vault / "moved"
    profile = unseal(new_home, stack.app.org, path, identity, receipt["sha256"])
    assert profile.authority and profile.restored and profile.org == stack.app.org
    result = replace(stack, app=profile, root=new_home / profile.org)
    stack.compose("stop", "api", "worker")
    checked = deploy(result)
    assert checked["activated"] and not checked["pending"] and not checked["migrations"]
    assert checked["api"]["enrollment"] and checked["api"]["smtp"]
    assert checked["worker"]["jobs"] and checked["worker"]["storage"]
    assert checked["worker"]["models"] == [model_report(stack)["primary"]]
    return result


def check(stack: Rehearsal, raw: dict) -> dict:
    stack.compose(
        "up", "--wait", "-d", "--wait-timeout", "120", "database", "objects", "office", "reader"
    )
    provision_database(stack, raw)
    report = deploy(stack)
    assert report["mode"] == "production" and report["api"]["smtp"]
    assert report["api"]["storage"] and report["worker"]["storage"]
    assert report["pending"] and not report["activated"]
    assert "preview" not in report["api"]
    pg = stack.compose(
        "exec",
        "-T",
        "database",
        "psql",
        "-X",
        "-At",
        "-U",
        "postgres",
        "-d",
        "catalog",
        "-c",
        "SELECT count(*)>0 AND bool_and(ssl) FROM pg_stat_ssl JOIN pg_stat_activity USING(pid) WHERE usename='catalog_api'",
        capture=True,
    )
    assert pg == "t"
    result = stack.compose(
        "exec",
        "-T",
        "office",
        "python",
        "/fixture/private_services.py",
        "check",
        data=json.dumps(credentials(stack)),
        capture=True,
    )
    browser = json.loads(result)
    assert all(browser.values())
    assert browser["inventoryCreated"] and browser["duplicateUnitRejected"]
    live = verify(stack)
    assert live["activated"] and not live["pending"] and not (stack.root / "first.json").exists()
    again = deploy(stack)
    assert again["activated"] and not again["migrations"]
    path = stack.root.parent / "connectors.json"
    write_private(path, proposal("river"))
    changes = prepare(stack, path)
    assert activate_changes(stack, changes)["activated"]
    fresh = replace(stack, app=read_profile(stack.root.parent, stack.app.org))
    assert show(fresh) == changes.summary()
    assert (
        fresh.compose(
            "exec",
            "-T",
            "office",
            "python",
            "/fixture/private_services.py",
            "connected",
            capture=True,
        )
        == "checked"
    )
    try:
        undo(fresh)
    except ValueError as error:
        assert "профиль" in str(error)
    else:
        raise AssertionError("Сброшены выбранные подключения")
    assert (
        fresh.compose(
            "exec",
            "-T",
            "office",
            "python",
            "/fixture/private_services.py",
            "disconnect",
            capture=True,
        )
        == "checked"
    )
    assert undo(fresh)["activated"]
    active = replace(stack, app=read_profile(stack.root.parent, stack.app.org))
    stack = move(connect_model(active))
    assert (
        stack.compose(
            "exec",
            "-T",
            "office",
            "python",
            "/fixture/private_services.py",
            "restored",
            capture=True,
        )
        == "checked"
    )
    return {
        "profileRecovery": True,
        "modelChecksumChecked": True,
        "modelTLS": True,
        "modelS3Read": True,
        "modelProfileRestored": True,
        "enrollmentRestored": True,
        "connectorsSwitched": True,
        "activeProfileProtected": True,
        "connectorsRestored": True,
        "databaseTLS": True,
        "objectStorageTLS": True,
        "separateStorageCredentials": True,
        "smtpProbe": True,
        "idempotentUpdate": True,
        "migrations": len(report["migrations"]),
        **browser,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--subnet")
    args = parser.parse_args()
    version = revision()
    build(version, True)
    execute(
        "build",
        "--file",
        "deploy/Dockerfile",
        "--target",
        "ml",
        "--tag",
        "spacefit-ml:t-" + version,
        ".",
        timeout=1800,
    )
    base = ROOT / ".local"
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="production-test-", dir=base) as directory:
        root = Path(directory)
        fixture = root / "fixture"
        fixture.mkdir(mode=0o700)
        raw = customer()
        raw["origin"] = "https://plans.example.org:8443"
        raw["storage"]["endpoint"] = "https://objects.example.org:9000"
        raw["email"].update(port=2525, username="staff")
        server_files(fixture, raw)
        home = root / "profiles"
        subnet = None
        if args.subnet:
            networks = list(IPv4Network(args.subnet).subnets(prefixlen_diff=1))
            subnet = str(networks[0])
            write_private(
                root / "entrance.json",
                {"networks": {"entrance": {"ipam": {"config": [{"subnet": str(networks[1])}]}}}},
            )
        create(
            home,
            "river",
            "Подбор у реки",
            free_port(),
            mode="production",
            customer=Customer.model_validate(raw),
            ca_file=fixture / "authorities.pem",
            subnet=subnet,
        )
        profile = read_profile(home, "river")
        stack = Rehearsal(profile, home / profile.org, version)
        try:
            print(json.dumps(check(stack, raw), ensure_ascii=False), flush=True)
        finally:
            stack.compose("down", "--volumes", "--timeout", "6")


if __name__ == "__main__":
    main()
