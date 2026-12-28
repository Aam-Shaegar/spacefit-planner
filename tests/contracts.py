import argparse
import json
import re
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import unquote, urlsplit

import httpx
from pydantic.json_schema import models_json_schema

from recognition.http import make_app
from recognition.network import Weights
from spacefit.domain.billing import Checkout, Offer, PaymentEvent, PaymentLink, StatementInput
from spacefit.domain.catalog import ChangeSet, Inventory, Publication
from spacefit.domain.handoff import Handoff, HandoffRequest
from spacefit.domain.model import Value
from spacefit.domain.operations import Rollout
from spacefit.domain.reconciliation import Register
from spacefit.domain.search import SearchQuery
from spacefit.domain.vision import ExtractRequest, Measurements
from spacefit.domain.visits import CrmMessage, Lead, Outcome, Receipt, Submission, Withdrawal
from spacefit.transport.context import Services
from spacefit.transport.http import create_app

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "schemas"
EXAMPLES: dict[str, tuple[type[Value], ...]] = {
    "api/search.md": (SearchQuery,),
    "api/visits.md": (Submission, Lead),
    "api/billing.md": (Offer, StatementInput),
    "api/vision.md": (ExtractRequest, Measurements, Rollout, Rollout),
    "api/catalog.md": (Publication,),
    "api/handoff.md": (HandoffRequest, Handoff),
    "integrations/stock.md": (ChangeSet, Inventory),
    "integrations/crm.md": (CrmMessage, Receipt, Outcome),
    "integrations/payment.md": (Checkout, PaymentLink, PaymentEvent),
    "operations/recovery.md": (Register,),
}


def documents() -> Iterator[Path]:
    yield from sorted([*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md")])


def examples(doc: Path, models: tuple[type[Value], ...]) -> list[Value]:
    blocks = re.findall(r"^```json\n(.*?)\n```$", doc.read_text(), re.S | re.M)
    if len(blocks) != len(models):
        raise ValueError(f"{doc.name} ожидается {len(models)} примеров, найдено {len(blocks)}")
    output = []
    for model, raw in zip(models, blocks, strict=True):
        value = model.model_validate_json(raw, by_alias=True, by_name=False)
        if model.model_validate_json(value.model_dump_json(by_alias=True)) != value:
            raise ValueError(f"Изменение данных при обмене {model.__name__}")
        output.append(value)
    return output


def check_customer_template(doc: Path) -> int:
    from secrets import token_urlsafe

    from scripts.install_config import Customer

    blocks = re.findall(r"^```json\n(.*?)\n```$", doc.read_text(), re.S | re.M)
    if len(blocks) != 1:
        raise ValueError("Ожидается один шаблон установки")
    raw = json.loads(blocks[0])
    for section, fields in (
        ("database", ("owner_password", "runtime_password")),
        ("storage", ("access", "secret", "worker_access", "worker_secret")),
        ("email", ("password",)),
    ):
        for field in fields:
            if raw[section][field] != "":
                raise ValueError("Оставьте поля секретов пустыми")
            raw[section][field] = token_urlsafe(34)
    Customer.model_validate(raw)
    return 1


def check_connector_template(doc: Path) -> int:
    from secrets import token_urlsafe

    from scripts.connections import NAMES, Records, merge, unique, validate

    blocks = re.findall(r"^```json\n(.*?)\n```$", doc.read_text(), re.S | re.M)
    if len(blocks) != 1:
        raise ValueError("Ожидается один шаблон подключений")
    raw = json.loads(blocks[0], object_pairs_hook=unique)
    org = raw.pop("org")
    if set(raw) != set(NAMES):
        raise ValueError("Укажите по одному примеру для каждого типа подключения")
    records: Records = {name: [] for name in NAMES}
    for section, entries in raw.items():
        fields = ("key",) if section == "stock" else ("key", "webhook")
        if len(entries) != 1:
            raise ValueError("Укажите один профиль")
        for field in fields:
            if entries[0][field] != "":
                raise ValueError("Оставьте поля секретов пустыми")
            entries[0][field] = token_urlsafe(34)
        merge(section, entries, records, org, False)
    validate(org, {"api": {}, "worker": {}}, records)
    return 1


def check_model_template(doc: Path) -> int:
    from hashlib import sha256
    from secrets import token_urlsafe

    from scripts.connections import unique
    from scripts.model_routes import Registration

    blocks = re.findall(r"^```json\n(.*?)\n```$", doc.read_text(), re.S | re.M)
    if len(blocks) != 1:
        raise ValueError("Ожидается один шаблон распознавания")
    raw = json.loads(blocks[0], object_pairs_hook=unique)
    if raw["key"] != "":
        raise ValueError("Оставьте ключ распознавания пустым")
    raw["key"] = token_urlsafe(34)
    for name in ("primary", "candidate"):
        if raw[name]["sha256"] != "":
            raise ValueError("Контрольная сумма предоставляется с весами")
        raw[name]["sha256"] = sha256(name.encode()).hexdigest()
    Registration.model_validate(raw)
    return 1


def verify_examples() -> int:
    total = 0
    for doc in documents():
        name = doc.relative_to(ROOT).as_posix().removeprefix("docs/")
        if name == "operations/installation.md":
            total += check_customer_template(doc)
        elif name == "operations/models.md":
            total += check_model_template(doc)
        elif name == "operations/connections.md":
            total += check_connector_template(doc)
        else:
            total += len(examples(doc, EXAMPLES.get(name, ())))
    for name in EXAMPLES:
        if not (ROOT / "docs" / name).is_file():
            raise ValueError(f"Пример потерян {name}")
    return total


def anchor(title: str) -> str:
    return re.sub(r"[^\w -]", "", title.strip().lower()).replace(" ", "-")


def link(root: Path, doc: Path, destination: str) -> str | None:
    url = urlsplit(destination)
    if url.username is not None or url.password is not None:
        raise ValueError("Закрытая ссылка")
    if url.hostname and url.scheme == "https":
        return destination
    if url.hostname == "127.0.0.1" and url.scheme == "http" and url.port in {51880, 52880, 53880}:
        return None
    if url.scheme or url.netloc:
        raise ValueError(f"Неизвестный адрес в {doc.name}")
    target = (doc.parent / unquote(url.path)).resolve() if url.path else doc
    if not target.is_relative_to(root) or not target.exists():
        raise ValueError(f"{doc.name} ведёт к отсутствующему файлу {destination}")
    if url.fragment:
        fragment = unquote(url.fragment)
        if target.suffix == ".md":
            titles = re.findall(r"^#{1,6}\s+(.+)$", target.read_text(), re.M)
            if fragment in {anchor(title) for title in titles}:
                return None
        elif match := re.fullmatch(r"L([0-9]+)(?:-L([0-9]+))?", fragment):
            first = int(match[1])
            last = int(match[2] or first)
            if 1 <= first <= last <= len(target.read_text().splitlines()):
                return None
        raise ValueError(f"Неизвестный фрагмент {doc.name} {destination}")
    return None


def links() -> tuple[int, set[str]]:
    external = set()
    count = 0
    for doc in documents():
        for item in re.findall(r"\[[^\]\n]+\]\(([^)\s]+)\)", doc.read_text()):
            count += 1
            if address := link(ROOT, doc, item):
                external.add(address)
    return count, external


SOURCES = frozenset(
    {
        "arxiv.org",
        "developer.mozilla.org",
        "developers.google.com",
        "docs.aws.amazon.com",
        "docs.docker.com",
        "docs.github.com",
        "docs.stripe.com",
        "downloads.rclone.org",
        "git-scm.com",
        "github.com",
        "google.github.io",
        "playwright.dev",
        "shapely.readthedocs.io",
        "www.itl.nist.gov",
        "www.postgresql.org",
        "www.statsmodels.org",
        "uvicorn.dev",
        "fastapi.tiangolo.com",
        "pydantic.dev",
    }
)


def reference(client: httpx.Client, address: str) -> int | None:
    url = httpx.URL(address)
    for attempt in range(5):
        if url.scheme != "https" or url.host not in SOURCES or url.port is not None or url.userinfo:
            raise ValueError(f"Проверьте источник {url.host}")
        try:
            with client.stream("GET", url) as response:
                if not response.has_redirect_location:
                    return response.status_code
                url = url.join(response.headers["location"])
        except httpx.HTTPError:
            if attempt == 0:
                continue
            return None
    raise ValueError(f"Цикл переходов {address}")


def verify_sources(external: set[str]) -> None:
    with (
        httpx.Client(timeout=12, trust_env=False) as client,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        addresses = sorted(external)
        missing = []
        for address, code in zip(
            addresses, pool.map(lambda url: reference(client, url), addresses), strict=True
        ):
            if code in {404, 410}:
                missing.append(address)
            outcome = "OK" if code and 200 <= code < 300 else "Не подтверждено"
            print(outcome, code, address)
    if missing:
        raise ValueError(f"Удалённые материалы {missing}")


def contracts() -> dict[str, dict]:
    services = Mock(spec_set=list(Services.__dataclass_fields__))
    api = create_app(services, "https://catalog.example.org", lambda: True)
    recognition = make_app(Mock(spec=Weights), "https://files.example.org/plans", "x" * 34)
    models = (
        CrmMessage,
        Receipt,
        Withdrawal,
        Outcome,
        Checkout,
        PaymentLink,
        PaymentEvent,
        Register,
    )
    _, messages = models_json_schema(
        [(model, "validation") for model in models], title="SpaceFit v1"
    )
    return {"http": api.openapi(), "recognition": recognition.openapi(), "messages": messages}


def encoded(schema: dict) -> str:
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def require_compatible(old, new, path: tuple[str, ...] = ()) -> None:
    if old == new:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        for key, before in old.items():
            if key in {"description", "summary", "title", "example", "examples"} and path[-1:] != (
                "properties",
            ):
                continue
            if (
                path == ("info",)
                and key == "version"
                and before.split(".")[0] == new.get(key, "").split(".")[0]
            ):
                continue
            if key not in new:
                raise ValueError("Удалено " + "/".join((*path, key)))
            require_compatible(before, new[key], (*path, key))
        if path[-1:] not in {
            ("paths",),
            ("schemas",),
            ("properties",),
            ("$defs",),
            ("responses",),
            ("content",),
            ("headers",),
            ("securitySchemes",),
        }:
            for key in new.keys() - old.keys():
                if key in {
                    "get",
                    "post",
                    "delete",
                    "patch",
                    "put",
                    "description",
                    "title",
                    "summary",
                    "examples",
                    "example",
                }:
                    continue
                if key == "parameters" and all(not item.get("required") for item in new[key]):
                    continue
                raise ValueError("Новое условие " + "/".join((*path, key)))
        return
    if path[-1:] == ("parameters",) and isinstance(old, list) and isinstance(new, list):
        remaining = {(item["in"], item["name"]): item for item in new}
        for item in old:
            require_compatible(
                item, remaining.pop((item["in"], item["name"]), None), (*path, item["name"])
            )
        if all(not item.get("required") for item in remaining.values()):
            return
    raise ValueError("Изменён контракт " + "/".join(path))


def verify_schemas(write: bool = False, base: str | None = None) -> int:
    if write:
        TARGET.mkdir(exist_ok=True)
    total = 0
    for name, schema in contracts().items():
        target = TARGET / (name + ".json")
        if base:
            ref = base + ":" + target.relative_to(ROOT).as_posix()
            previous = subprocess.run(
                ["git", "show", "--end-of-options", ref], capture_output=True, check=True, cwd=ROOT
            )
            require_compatible(json.loads(previous.stdout), schema)
        if write:
            target.write_text(encoded(schema))
        elif target.read_text() != encoded(schema):
            raise ValueError(f"Схема {name} расходится с реализацией")
        total += sum(len(items) for items in schema.get("paths", {}).values())
    return total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--base")
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    count, external = links()
    print(f"Ссылки {count}, уникальные внешние {len(external)}, примеры {verify_examples()}")
    print(f"Операции HTTP и ML {verify_schemas(args.write, args.base)}")
    if args.online:
        verify_sources(external)


if __name__ == "__main__":
    main()
