import json
import shutil
import tempfile
from dataclasses import dataclass, field
from dataclasses import replace as clone
from pathlib import Path
from secrets import token_hex
from typing import Any

from pydantic import TypeAdapter

from scripts.company import replace, verify, verify_images
from scripts.company_stack import Stack
from scripts.install_config import (
    Installation,
    check_access,
    private_bytes,
    read_profile,
    write_private,
)
from scripts.model_routes import KEY, ROUTES, active, compatible
from spacefit.domain.catalog import Feed
from spacefit.service.partners import Profiles

NAMES = {
    "crm": "SPACEFIT_CRM_PROFILES",
    "payments": "SPACEFIT_PAYMENT_PROFILES",
    "stock": "SPACEFIT_STOCK_FEEDS",
}
Files = dict[str, dict[str, str]]
Records = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class Proposal:
    organization: str
    project: str
    access: str
    files: Files = field(repr=False)
    records: Records = field(repr=False)
    changed: bool

    def summary(self) -> dict[str, list[str]]:
        return {
            name: sorted(record[identity(name)] for record in entries)
            for name, entries in self.records.items()
        }


def identity(name: str) -> str:
    return "source" if name == "stock" else "id"


def unique(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Повтор поля в закрытом файле")
        result[key] = value
    return result


def current(stack: Stack) -> tuple[Files, Records]:
    if stack.local:
        raise ValueError("Внешние подключения доступны на стенде и в рабочей установке")
    if read_profile(stack.root.parent, stack.app.org) != stack.app:
        raise ValueError("Профиль изменился. Повторите проверку")
    return read_files(stack)


def read_files(stack: Stack) -> tuple[Files, Records]:
    folder = stack.root / stack.app.access
    files = {
        name: json.loads((folder / (name + ".json")).read_bytes(), object_pairs_hook=unique)
        for name in ("api", "worker")
    }
    api, worker = files["api"], files["worker"]
    if api.get(NAMES["crm"]) != worker.get(NAMES["crm"]):
        raise ValueError("Профили CRM в API и обработчике расходятся")
    records = {
        name: json.loads(api.get(key, "[]"), object_pairs_hook=unique)
        for name, key in NAMES.items()
    }
    return files, records


def validate(org: str, files: Files, records: Records) -> None:
    if {KEY, ROUTES} & files["api"].keys():
        raise ValueError("Ключ распознавания доступен только обработчику")
    if active(org, files["worker"]) and any(
        value == files["worker"][KEY]
        for credentials in files.values()
        for name, value in credentials.items()
        if name != KEY
    ):
        raise ValueError("Для распознавания нужен отдельный ключ")
    keys = {
        value
        for payload in files.values()
        for name, value in payload.items()
        if name not in NAMES.values()
    }
    for name, entries in records.items():
        raw = json.dumps(entries, ensure_ascii=False)
        if name == "stock":
            TypeAdapter(tuple[Feed, ...]).validate_json(raw)
        else:
            Profiles(raw, False, payment=name == "payments")
        found = set()
        for row in entries:
            address = row[identity(name)]
            if row["org"] != org or address in found:
                raise ValueError
            found.add(address)
            for column in ("key",) if name == "stock" else ("key", "webhook"):
                value = row[column]
                if (
                    value in keys
                    or not value.isascii()
                    or not value.isprintable()
                    or value.strip() != value
                    or len(value) > 512
                ):
                    raise ValueError
                keys.add(value)
    if any(
        len(json.dumps(data, ensure_ascii=False, indent=2).encode()) > 1048576
        for data in files.values()
    ):
        raise ValueError


def show(stack: Stack) -> dict[str, list[str]]:
    files, records = current(stack)
    try:
        validate(stack.app.org, files, records)
        return Proposal(
            stack.app.org, stack.app.project, stack.app.access, files, records, False
        ).summary()
    except (ValueError, TypeError, KeyError):
        raise ValueError("Проверьте действующие подключения и организацию") from None


def merge(name: str, entries: list[dict], records: Records, org: str, rotate: bool) -> bool:
    if not isinstance(entries, list) or not entries or len(entries) > 100:
        raise ValueError
    existing = {row[identity(name)]: i for i, row in enumerate(records[name])}
    inserted = set()
    changed = False
    for new in entries:
        if not isinstance(new, dict) or "org" in new:
            raise ValueError
        record = {**new, "org": org}
        key = record[identity(name)]
        if not isinstance(key, str) or key in inserted:
            raise ValueError
        inserted.add(key)
        if key not in existing:
            records[name].append(record)
            changed = True
            continue
        index = existing[key]
        old = records[name][index]
        if old == record:
            continue
        if (
            not rotate
            or old.keys() != record.keys()
            or any(old[k] != record[k] for k in old if k not in ("key", "webhook"))
        ):
            raise ValueError("Изменить можно только ключи существующего подключения")
        records[name][index] = record
        changed = True
    return changed


def prepare(stack: Stack, path: Path, *, rotate: bool = False) -> Proposal:
    files, records = current(stack)
    data = private_bytes(path)
    try:
        raw = json.loads(data, object_pairs_hook=unique)
        if (
            not isinstance(raw, dict)
            or raw.pop("org", None) != stack.app.org
            or not raw
            or not set(raw) <= NAMES.keys()
        ):
            raise ValueError
        changed = False
        for name, entries in raw.items():
            if merge(name, entries, records, stack.app.org, rotate):
                changed = True
                key = NAMES[name]
                value = json.dumps(records[name], separators=(",", ":"), ensure_ascii=False)
                files["api"][key] = value
                if name == "crm":
                    files["worker"][key] = value
        validate(stack.app.org, files, records)
        return Proposal(stack.app.org, stack.app.project, stack.app.access, files, records, changed)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError(
            "Проверьте организацию, форматы профилей, HTTPS и уникальность ключей. Для смены ключа укажите --rotate. Для нового адреса создайте другой профиль."
        ) from None


def refresh(stack: Stack) -> dict:
    stack.compose(
        "up",
        "-d",
        "--force-recreate",
        "--no-deps",
        "--wait",
        "--wait-timeout",
        "120",
        "api",
        "worker",
    )
    return verify(stack)


def guard(stack: Stack) -> None:
    current(stack)
    record = stack.root / "running.json"
    if not record.exists():
        raise ValueError("Сначала запустите установку с помощью up")
    release = json.loads(private_bytes(record))
    if release["version"] != stack.version:
        raise ValueError("Версия изменилась")
    verify_images(release)


def recover_switch(stack: Stack) -> None:
    marker = stack.root / "switch.json"
    if marker.exists():
        guard(stack)
        state = json.loads(private_bytes(marker))
        if state.get("project") != stack.app.project or stack.app.access not in (
            state["old"],
            state["new"],
        ):
            raise ValueError("Не совпадают установка и запись переключения")
        refresh(stack)
        marker.unlink()


def protect(records: Records, state: dict) -> None:
    needed = state.get("requires")
    if not isinstance(needed, dict) or set(needed) != {"crm", "payments"}:
        raise ValueError("Сначала обновите установку с помощью up")
    for section, identifiers in needed.items():
        available = {record["id"] for record in records[section]}
        if not isinstance(identifiers, list) or not set(identifiers) <= available:
            raise ValueError(
                "Подключённый профиль требуется для заявок или заказов. Сохраните его при переключении."
            )


def switch(stack: Stack, target: str) -> dict:
    marker = stack.root / "switch.json"
    profile = Installation.model_validate(
        {**stack.app.model_dump(), "access": target, "previous_access": stack.app.access}
    )
    check_access(stack.root, profile)
    candidate = clone(stack, app=profile)
    files, records = read_files(candidate)
    validate(candidate.app.org, files, records)
    state = stack.commission("manage")
    protect(records, state)
    previous = read_files(stack)[0]["worker"]
    changed = any(previous.get(name) != files["worker"].get(name) for name in (KEY, ROUTES))
    models = active(stack.app.org, files["worker"])
    if changed:
        compatible(models, state)
        if models:
            candidate.commission("models")
    write_private(marker, {"project": profile.project, "old": stack.app.access, "new": target})
    try:
        report = refresh(candidate)
        protect(records, report)
        if changed:
            compatible(models, report)
        replace(stack.root / "profile.json", profile.model_dump(mode="json"))
    except Exception:
        try:
            refresh(stack)
        except Exception:
            raise ValueError(
                "Подключения не применены. Требуется восстановление рабочей версии через up"
            ) from None
        marker.unlink()
        raise ValueError("Проверка служб не пройдена. Прежняя конфигурация восстановлена") from None
    marker.unlink()
    return report


def activate_changes(stack: Stack, batch: Proposal) -> dict:
    guard(stack)
    if (
        batch.organization != stack.app.org
        or batch.project != stack.app.project
        or batch.access != stack.app.access
    ):
        raise ValueError("Данные относятся к другой версии установки")
    if not batch.changed:
        return {"unchanged": True}
    name = "access-" + token_hex(10)
    path = stack.root / name
    with tempfile.TemporaryDirectory(dir=stack.root, prefix=".connect-") as work:
        new = Path(work)
        for source in (stack.root / stack.app.access).iterdir():
            if source.name in ("api.json", "worker.json"):
                write_private(new / source.name, batch.files[source.stem], mount=True)
            else:
                write_private(new / source.name, source.read_text(), mount=True)
        new.rename(path)
    try:
        return switch(stack, name)
    except Exception:
        if (
            not (stack.root / "switch.json").exists()
            and read_profile(stack.root.parent, stack.app.org) == stack.app
        ):
            shutil.rmtree(path)
        raise


def undo(stack: Stack) -> dict:
    guard(stack)
    if not stack.app.previous_access:
        raise ValueError("Предыдущие подключения отсутствуют")
    return switch(stack, stack.app.previous_access)
