import json

import httpx
import pytest
from pydantic import ValidationError

from spacefit.domain.search import SearchQuery
from spacefit.transport.contract import Failure
from spacefit.worker import Worker
from tests.contracts import (
    ROOT,
    TARGET,
    examples,
    link,
    links,
    reference,
    require_compatible,
    verify_examples,
    verify_schemas,
    verify_sources,
)


def test_annotations_include_only_test_location_and_phase():
    from tests.support import failure_annotation

    path = "tests/test_contracts.py"
    assert failure_annotation((path, 4, "test_reply[private value]"), "call") == (
        "::error file=tests/test_contracts.py,line=5::pytest call test_reply"
    )
    assert failure_annotation((path, 0, "TestApi.test_reply"), "setup") == (
        "::error file=tests/test_contracts.py,line=1::pytest setup test_reply"
    )
    assert failure_annotation((path, None, "test_reply"), "call") is None
    assert failure_annotation((path, 1, "test_reply\nextra"), "call") is None
    assert failure_annotation(("/tmp/test_reply.py", 1, "test_reply"), "call") is None
    assert failure_annotation((path, 1, "test_reply"), "unexpected") is None


def test_published_contracts_and_examples():
    assert verify_schemas() > 0
    assert verify_examples() > 0
    count, urls = links()
    assert count > len(urls) > 0


def test_link_target_and_line_ranges(tmp_path):
    doc = tmp_path / "example.md"
    doc.write_text("# Набор мебели\n")
    (tmp_path / "tools.py").write_text("value = 1\n")
    for destination in ("#набор-мебели", "tools.py#L1", "example.md#набор-мебели"):
        link(tmp_path, doc, destination)
    for destination in (
        "unknown",
        "../",
        "tools.py#L0",
        "tools.py#L1-L2",
        "#несуществующий",
        "http://example.org",
    ):
        with pytest.raises(ValueError):
            link(tmp_path, doc, destination)


def test_source_checks_redirects_and_never_treats_removed_pages_as_available(monkeypatch, capsys):
    def respond(request):
        if request.url.path == "/start":
            return httpx.Response(301, headers={"Location": "/new"})
        if request.url.path == "/unavailable":
            raise httpx.TimeoutException("timeout")
        if request.url.path == "/unsafe":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/"})
        return httpx.Response(200 if request.url.path == "/new" else 410)

    base = "https://docs.github.com"
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert reference(client, base + "/start") == 200
        assert reference(client, base + "/unavailable") is None
        with pytest.raises(ValueError):
            reference(client, base + "/unsafe")
        assert reference(client, base + "/old") == 410
    monkeypatch.setattr(
        "tests.contracts.reference",
        lambda client, url: None if url.endswith("/unavailable") else 404,
    )
    verify_sources({base + "/unavailable"})
    assert "Не подтверждено" in capsys.readouterr().out
    with pytest.raises(ValueError):
        verify_sources({base + "/old"})


def test_wrong_type_in_document(tmp_path):
    doc = tmp_path / "example.md"
    doc.write_text(
        '```json\n{"catalogRevision":"north-42","furnitureRevision":"home-7","route":{"from":"entrance","to":"balcony","widthMm":"800"}}\n```\n'
    )
    with pytest.raises(ValidationError):
        examples(doc, (SearchQuery,))


def test_compatible_extension_and_rejected_changes():
    properties = {"widthMm": {"type": "integer"}, "title": {"type": "string"}}
    base = {"properties": properties, "required": ["widthMm"]}
    change = {**base, "properties": {**properties, "notes": {"type": "string"}}}
    require_compatible(base, change)
    for invalid in (
        {"properties": {"widthMm": {"type": "integer"}}, "required": ["widthMm"]},
        {**base, "required": []},
        {**change, "required": ["widthMm", "notes"]},
        {**base, "properties": {**properties, "widthMm": {"type": "number"}}},
        {
            **base,
            "properties": {**properties, "widthMm": {"type": "integer", "minimum": 2}},
        },
    ):
        with pytest.raises(ValueError):
            require_compatible(base, invalid)
    header = {"in": "header", "name": "X-Project-Id", "required": False}
    require_compatible({"parameters": []}, {"parameters": [header]})
    with pytest.raises(ValueError):
        require_compatible({"parameters": []}, {"parameters": [{**header, "required": True}]})
    with pytest.raises(ValueError):
        require_compatible({"parameters": [header]}, {"parameters": []})


@pytest.mark.integration
def test_live_schema_and_readme_query(live):
    client, db, settings = live
    expected = json.loads((TARGET / "http.json").read_text())
    browser = expected["components"]["securitySchemes"]["Browser"]
    assert browser == {"type": "apiKey", "in": "cookie", "name": "sf_session"}
    browser["name"] += "_" + str(client.base_url.port)
    assert client.get("/openapi.json").raise_for_status().json() == expected
    paths = expected["paths"]
    assert paths["/api/v1/admin"]["get"]["security"] == [{"Browser": []}]
    assert paths["/api/v1/searches"]["post"]["security"] == [{"Browser": []}, {"Widget": []}]
    assert paths["/api/v1/sync/changes"]["post"]["security"] == [{"StockFeed": []}]
    for route in ("crm", "payment"):
        key = "/api/v1/hooks/" + route + "/{org}/{channel}"
        body = paths[key]["post"]["requestBody"]
        assert (
            body["required"]
            and "eventId" in body["content"]["application/json"]["schema"]["required"]
        )
    models = examples(ROOT / "docs/api/search.md", (SearchQuery,))
    query = models[0].model_dump(mode="json", by_alias=True, exclude_unset=True)
    client.post("/api/v1/session").raise_for_status()
    assert browser["name"] in client.cookies
    headers = {"Idempotency-Key": "published"}
    start = client.post("/api/v1/searches", headers=headers, json=query)
    assert start.status_code == 202
    assert Worker(db, settings).once(("search",))
    result = client.get("/api/v1/searches/" + start.json()["id"]).raise_for_status().json()
    card = result["results"][0]
    assert card["planRevision"] == "p17-4" and set(card["unitIds"]) == {"a12", "a24"}
    assert card["clearanceMm"] == {"nominal": 950, "lowerBound": 900}
    invalid = client.post("/api/v1/searches", headers=headers, json={**query, "route": {}})
    failure = Failure.model_validate(invalid.json())
    assert invalid.status_code == 422 and failure.errors
