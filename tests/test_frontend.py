import httpx
import pytest

from scripts.smoke import web_ready

JS = "/assets/main-H8x_q.js"
CSS = "/assets/index-AB.css"
SHELL = f"""<!doctype html>
<title>Планы на набережной</title>
<link rel="stylesheet" href="{CSS}">
<div id="root"></div>
<script type="module" src="{JS}"></script>"""


def examine(page, script="text/javascript", content="export {}"):
    requested = []

    def respond(request):
        requested.append(request.url.path)
        assert request.url.host == "site.example.org"
        if request.url.path == "/":
            return httpx.Response(200, text=page, headers={"content-type": "text/html"})
        if request.url.path == JS:
            return httpx.Response(200, text=content, headers={"content-type": script})
        if request.url.path == CSS:
            return httpx.Response(200, text="body {}", headers={"content-type": "text/css"})
        return httpx.Response(404)

    with httpx.Client(
        base_url="https://site.example.org", transport=httpx.MockTransport(respond)
    ) as client:
        web_ready(client)
    return sorted(requested)


@pytest.mark.parametrize("mime", ["text/javascript", "application/javascript; charset=utf-8"])
def test_verify_an_unbranded_site_loads_both_resources(mime):
    assert examine(SHELL, script=mime) == sorted(["/", JS, CSS])


@pytest.mark.parametrize(
    ("page", "mime", "content"),
    [
        ("SpaceFit", "text/javascript", "script"),
        (SHELL.replace(JS, CSS), "text/javascript", "script"),
        (SHELL.replace(CSS, "https://other.example.org" + CSS), "text/javascript", "script"),
        (SHELL, "text/html", SHELL),
        (SHELL, "text/javascript", ""),
        (SHELL.replace(JS, "/assets/gone.js"), "text/javascript", "script"),
    ],
)
def test_incomplete_or_incorrect_web_response_fails_the_check(page, mime, content):
    with pytest.raises((ValueError, httpx.HTTPStatusError)):
        examine(page, mime, content)
