import os
import shutil
import stat
import subprocess
import sys
import tarfile
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from scripts.guard import inspect
from scripts.local import postgres
from spacefit.adapters.archive import ProtectedArchive, age, digest
from spacefit.domain.recovery import Archive, Inventory, Stored
from spacefit.repository.db import Database, migrate
from spacefit.repository.recovery import PgRecovery
from spacefit.repository.seed import seed
from spacefit.service.recovery import transfer


def sample(data=b"example"):
    return Stored(
        org="north",
        project="home",
        key="assets/img",
        mime="image/png",
        size=len(data),
        sha256=sha256(data).hexdigest(),
    )


def content(*files):
    return Inventory(
        at=datetime.now(UTC),
        database="planner",
        server=180007,
        changes={"start": "0" * 64},
        counts={"organizations": 1},
        files=files,
    )


def test_refuse_ambiguous_destinations_foreign_paths_and_incomplete_inventories():
    for value in (
        "dbname=postgres host=/tmp user=spacefit",
        "dbname=planner host=db user=u",
        "host=/tmp user=u",
        "dbname=planner host=/tmp user=u options=-csynchronous_commit=off",
    ):
        with pytest.raises(ValueError):
            PgRecovery(value)
    PgRecovery("dbname=planner host=db user=u sslmode=verify-full")
    for path in (
        "assets/../file",
        "imports/",
        "/assets/a",
        "layers/1/name.json",
        "exports/file",
        "previews/1",
    ):
        with pytest.raises(ValidationError):
            Stored.model_validate({**sample().model_dump(), "key": path})
    with pytest.raises(ValidationError):
        content(sample(), sample())
    for hashes in ((), ("f" * 64,)):
        with pytest.raises(ValidationError):
            Archive(snapshot=content(sample()), dump="1" * 64, object_hashes=hashes)


def test_secrets_and_archives_blocked_before_commit():
    for name in ("source.age", "identity.agekey", "repository.bundle"):
        with pytest.raises(ValueError):
            inspect(name, b"example")
    with pytest.raises(ValueError):
        inspect("secret.txt", ("AGE-" + "SECRET-KEY-" + "A" * 32).encode())


def test_no_production_switch_to_keep_links_and_no_config_in_trace():
    args = [
        sys.executable,
        "-m",
        "spacefit.backup",
        "restore",
        "x.age",
        "--scratch",
        ".",
        "--key",
        "key",
        "--sha256",
        "1" * 64,
    ]
    env = {
        "PATH": os.environ["PATH"],
        "SPACEFIT_ENV": "production",
        "SPACEFIT_RESTORE_DATABASE_URL": "sensitive-local-value",
    }
    for switches, code in ((["--development-shares"], 2), ([], 1)):
        proc = subprocess.run([*args, *switches], capture_output=True, env=env, check=False)
        assert proc.returncode == code and not proc.stdout
        assert b"sensitive-local-value" not in proc.stderr and b"Traceback" not in proc.stderr


@pytest.fixture
def keys(tmp_path):
    if not all(map(shutil.which, ("age", "age-keygen"))):
        pytest.skip("Требуются age и age-keygen")
    private = tmp_path / "identity"
    recipient = tmp_path / "recipient"
    for args in (["-o", str(private)], ["-y", "-o", str(recipient), str(private)]):
        subprocess.run(["age-keygen", *args], check=True, capture_output=True)
    return private, recipient


def test_sealed_backup_validates_every_member_before_first_write(tmp_path, keys):
    private, recipient = keys
    vault = ProtectedArchive()
    target = tmp_path / "complete.age"
    source = tmp_path / "dump"
    source.write_bytes(b"synthetic-database")
    with pytest.raises(ValueError):
        vault.seal(target, recipient, content(sample()), source, lambda _: b"changed")
    assert not target.exists()
    source.with_name("source.tar").unlink()
    received = b"example"
    result = vault.seal(target, recipient, content(sample()), source, lambda _: received)
    assert result == digest(target) and stat.S_IMODE(target.stat().st_mode) == 0o600
    assert b"synthetic-database" not in target.read_bytes()
    receipt = transfer(tmp_path, vault, target, private, expected=result)
    assert receipt.objects == 1 and receipt.action == "verify"
    with pytest.raises(ValueError):
        vault.seal(target, recipient, content(), source, lambda _: received)
    with pytest.raises(ValueError):
        transfer(tmp_path, vault, target, private, expected="a" * 64)
    with pytest.raises(ValueError):
        transfer(tmp_path, vault, target, recipient, expected=result)
    writes = []
    plain = source.with_name("source.tar")
    with tarfile.open(plain) as archive:
        offset = archive.getmember("files/0000000000").offset_data
    with plain.open("r+b") as output:
        output.seek(offset)
        output.write(b"X")
    tampered = tmp_path / "tampered.age"
    age("--encrypt", "-R", str(recipient), "-o", str(tampered), str(plain))
    with pytest.raises(ValueError, match="элемент"):
        vault.unpack(
            tampered,
            private,
            digest(tampered),
            tmp_path / "second",
            lambda _, data: writes.append(data),
        )
    assert writes == []


def test_symlink_is_never_extracted(keys, tmp_path):
    private, recipient = keys
    invalid = tmp_path / "unsafe.age"
    plain = tmp_path / "unsafe.tar"
    with tarfile.open(plain, "w") as archive:
        link = tarfile.TarInfo("database.dump")
        link.type = tarfile.SYMTYPE
        link.linkname = "elsewhere"
        archive.addfile(link)
        archive.addfile(tarfile.TarInfo("manifest.json"))
    age("--encrypt", "-R", str(recipient), "-o", str(invalid), str(plain))
    with pytest.raises(ValueError, match="структура"):
        transfer(tmp_path, ProtectedArchive(), invalid, private, expected=digest(invalid))
    assert not (tmp_path / "elsewhere").exists()


@pytest.mark.integration
def test_fresh_public_schema_restore_revokes_access_and_refuses_in_place(tmp_path):
    if os.getuid() == 0 or not all(
        map(shutil.which, ("initdb", "pg_ctl", "pg_dump", "pg_restore"))
    ):
        pytest.skip("Нужен непривилегированный пользователь и сервер PostgreSQL в PATH")
    path = tmp_path / "planner.dump"
    with postgres(tmp_path / "origin") as dsn:
        migrate(dsn)
        with closing(Database(dsn)) as db, db.transaction() as conn:
            seed(db, 1)
            conn.execute(
                """INSERT INTO launch_reviews(org,version,environment,settings_version,catalog_revision,
                stock_version,stock,visits,recovery,disputes)
                VALUES('north',1,'production',0,'north-42',0,true,true,true,true)"""
            )
            conn.execute(
                """INSERT INTO handoffs(org,id,actor,kind,revision)
                VALUES('north','pending','fixture','suspend','north-42')"""
            )
            conn.execute(
                """INSERT INTO staff_invites(org,id,email,role,digest,enrolling_session,sealed,setup_until)
                VALUES('north','pending','admin@example.org','admin','sample','old-session','pending',now()+interval '10 minutes')"""
            )
            conn.execute(
                """INSERT INTO leads(org,project,actor,id,request_key,request_hash,unit_id,plan_id,channel,consent_version,
                appointment_at,stage,updates) VALUES('north','catalog','fixture','visit','key','hash','a12','p17-4','@inbox',1,
                now()+interval '1 day','confirmed',true)"""
            )
            conn.execute(
                """INSERT INTO visit_notices(org,lead_id,id,audience,stage,state,attempts,lease)
                VALUES('north','visit','letter','buyer','confirmed','sending',1,'old-lease'),
                ('north','visit','letter-2','buyer','cancelled','pending',0,NULL)"""
            )
            conn.execute(
                "INSERT INTO sessions(digest,actor,org,expires_at) VALUES('sample','fixture','north',now()+interval '1 hour')"
            )
            conn.execute(
                "INSERT INTO challenges VALUES('test','north','fixture','test@example.com',now()+interval '1 hour')"
            )
        backup = PgRecovery(dsn)
        snapshot = backup.snapshot(path)
        with pytest.raises(ValueError, match="пустой"):
            backup.restore(path, snapshot, False)
    with postgres(tmp_path / "target") as dsn:
        PgRecovery(dsn).restore(path, snapshot, False)
        assert migrate(dsn) == []
        with closing(Database(dsn)) as db, db.transaction() as conn:
            assert conn.execute("SELECT revoked_at FROM handoffs WHERE id='pending'").fetchone()[
                "revoked_at"
            ]
            assert not conn.execute(
                "SELECT 1 FROM sessions UNION SELECT 1 FROM challenges UNION SELECT 1 FROM staff_invites"
            ).fetchone()
            version = conn.execute(
                "SELECT body FROM plan_revisions WHERE org='north' AND id='p17-4'"
            ).fetchone()
            assert version["body"]["id"] == "p17-4"
            assert snapshot.counts["launch_reviews"] == 1
            assert conn.execute(
                "SELECT version,stock OR visits OR recovery OR disputes AS checked FROM launch_reviews WHERE org='north'"
            ).fetchone() == {"version": 2, "checked": False}
            assert snapshot.counts["visit_notices"] == 2
            assert (
                conn.execute(
                    "SELECT count(*) AS n FROM visit_notices WHERE state='skipped' AND lease IS NULL"
                ).fetchone()["n"]
                == 2
            )


def test_recovery_rejects_mixed_modes_before_handling_any_files(tmp_path):
    vault = ProtectedArchive()
    args = (tmp_path, vault, Path("copy.age"), Path("identity"))
    for params in ({"keep_shares": True}, {"db": object()}, {"files": object()}, {}):
        with pytest.raises(ValueError):
            transfer(*args, **params)
    assert not list(tmp_path.iterdir())
