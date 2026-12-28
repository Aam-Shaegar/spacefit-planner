import socket
import subprocess
import sys

import pytest

from scripts import company
from scripts.install_config import Customer, create, read_profile, write_private
from tests.test_installer import customer


def test_doctor_checks_local_engine_without_creating_data(tmp_path, monkeypatch, capsys):
    from scripts import startup

    def reply(*args, **kwargs):
        assert kwargs["capture"]
        return {
            "context": "unix:///var/run/docker.sock",
            "version": "linux/arm64 29.1.3",
            "compose": "5.0.1",
        }[args[0]]

    monkeypatch.setattr(startup, "execute", reply)
    profile = tmp_path / "profiles"
    monkeypatch.setattr(sys, "argv", ["company", "--home", str(profile), "doctor"])
    company.main()
    printed = capsys.readouterr().out
    assert "linux/arm64" in printed and "5.0.1" in printed and "Свободный порт" in printed
    assert not profile.exists()


@pytest.mark.parametrize(
    "engine,version,compose",
    [
        ("ssh://private@example.org", "linux/amd64 29.0.0", "2.36.0"),
        ("unix:///run/docker.sock", "windows/amd64 29.0.0", "2.36.0"),
        ("unix:///run/docker.sock", "linux/amd64 29.0.0", "1.29.2"),
        ("unix:///run/docker.sock", "linux/amd64 29.0.0", ""),
    ],
)
def test_preflight_refuses_nonlocal_or_unsupported_engine(monkeypatch, engine, version, compose):
    from scripts import startup

    results = iter([engine, version, compose])
    monkeypatch.setattr(startup, "execute", lambda *a, **kw: next(results))
    with pytest.raises(ValueError) as error:
        startup.engine()
    assert "private" not in str(error.value)


def test_no_engine_actionable_message(monkeypatch):
    from scripts import startup

    def unavailable(*a, **kw):
        raise subprocess.CalledProcessError(1, "private")

    monkeypatch.setattr(startup, "execute", unavailable)
    with pytest.raises(ValueError, match="Docker") as error:
        startup.engine()
    assert "private" not in str(error.value)


def test_allocate_reuse_and_conflicts(tmp_path):
    from scripts.startup import demo_profile, port_for

    create(tmp_path, "west", "Запад", 53880)
    second = demo_profile(tmp_path, "east", name="Восток")
    assert second.port != 53880
    assert demo_profile(tmp_path, "east") == second
    with pytest.raises(ValueError, match="порт"):
        demo_profile(tmp_path, "east", port=54002)
    with pytest.raises(ValueError, match="название"):
        demo_profile(tmp_path, "east", name="Парк")
    with pytest.raises(ValueError):
        demo_profile(tmp_path, "../east")
    for number in [0, -5, 1023, 65536, 53880, second.port]:
        with pytest.raises(ValueError):
            port_for(tmp_path, number)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        with pytest.raises(ValueError, match="занят"):
            demo_profile(tmp_path, "river", port=sock.getsockname()[1])
    assert not (tmp_path / "river").exists()
    assert read_profile(tmp_path, "east") == second


@pytest.mark.parametrize("command", ["demo", "showcase"])
def test_demo_never_touches_existing_production(tmp_path, monkeypatch, command):
    from scripts import startup

    setup = create(
        tmp_path,
        "river",
        "Река",
        54001,
        mode="production",
        customer=Customer.model_validate(customer()),
    )
    monkeypatch.setattr(startup, "engine", lambda: "ok")
    monkeypatch.setattr(
        sys, "argv", ["company", "--home", str(tmp_path), command, "river", "--no-open"]
    )
    monkeypatch.setattr(
        company, "deploy", lambda *a, **kw: pytest.fail("запущена рабочая установка")
    )
    with pytest.raises(ValueError, match="демонстрац"):
        company.main()
    assert read_profile(tmp_path, "river") == setup


def test_demo_does_not_print_private_codes_or_trigger_browser_without_terminal(
    tmp_path, monkeypatch, capsys
):
    from scripts import startup

    monkeypatch.setattr(startup, "engine", lambda: "ok")
    monkeypatch.setattr(company, "private_screen", lambda: pytest.fail("нужен терминал"))
    monkeypatch.setattr(company.webbrowser, "open", lambda *a: pytest.fail("открыт браузер"))
    monkeypatch.setattr(
        company,
        "deploy",
        lambda stack: {"activated": False, "pending": True, "private": "never-print"},
    )
    monkeypatch.setattr(sys, "argv", ["company", "--home", str(tmp_path), "demo", "--no-open"])
    company.main()
    output = capsys.readouterr().out
    profile = read_profile(tmp_path, "showroom")
    assert profile.origin in output and "enter showroom" in output
    assert "never-print" not in output and "@" not in output


def test_recorded_image_change_blocks_restart_before_migration(tmp_path, monkeypatch):
    create(tmp_path, "lake", "На озере", 53880)
    stack = company.load(tmp_path, "lake")
    write_private(
        stack.root / "running.json", {"version": stack.version, "images": {"site": "approved"}}
    )
    monkeypatch.setattr(company, "resolve", lambda name: "replaced")
    monkeypatch.setattr(
        company, "build", lambda *a, **kw: pytest.fail("начата сборка до сверки версии")
    )
    with pytest.raises(ValueError, match="изменился"):
        company.deploy(stack)


def test_new_demo_invite_replaces_lost_or_expired_local_copy(tmp_path, monkeypatch):
    create(tmp_path, "river", "Дом", 53880)
    stack = company.load(tmp_path, "river")

    def replace(stack):
        company.replace(
            stack.root / "first.json",
            {"email": stack.app.admin, "expires": 4_000_000_000, "code": "new"},
        )

    monkeypatch.setattr(company, "invitation", replace)
    for remaining in (None, 1):
        if remaining:
            company.replace(
                stack.root / "first.json",
                {"email": stack.app.admin, "expires": remaining, "code": "expired"},
            )
        invitation = company.demo_invite(stack, {"activated": False, "pending": True})
        assert invitation is not None and invitation["code"] == "new"
    assert company.demo_invite(stack, {"activated": True, "pending": False}) is None


def test_distinct_customer_sites_require_distinct_host_names(tmp_path):
    raw = customer()
    create(
        tmp_path, "first", "Первый", 53101, mode="production", customer=Customer.model_validate(raw)
    )
    raw["origin"] = "https://plans.example.org:5443"
    raw["storage"]["bucket"] = "second-files"
    with pytest.raises(ValueError, match="имя хоста"):
        create(
            tmp_path,
            "second",
            "Второй",
            53102,
            mode="staging",
            customer=Customer.model_validate(raw),
        )
    assert not (tmp_path / "second").exists()
