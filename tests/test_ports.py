import ast
from pathlib import Path

from spacefit.domain.model import Layout, Placement, Status, Violation
from spacefit.domain.search import Candidate, Problem
from spacefit.example import home, passage, room_plan
from spacefit.service.errors import Unavailable
from spacefit.service.placement import PlacementService


class BadSolver:
    version = "bad-test"

    def propose(self, problem, deadline):
        yield Candidate(
            positions=(Placement(item_id="desk-1", room_id="living", x=0, y=1200),), score=10**12
        )


class NegativeCheck:
    version = "reject-test"

    def check(self, problem, candidate):
        assert candidate.positions[0].x == 0
        return Layout(
            plan_revision=problem.plan.id,
            furniture_revision=problem.furniture.id,
            status=Status.CONFLICT,
            positions=candidate.positions,
            violations=(
                Violation(code="door", message="Зона двери", objects=("desk-1", "entrance")),
            ),
        )


class FailedCheck:
    version = "failure-test"

    def check(self, problem, candidate):
        raise Unavailable("Тестовый отказ")


def test_sf05_high_score_does_not_override_validation():
    problem = Problem(plan=room_plan(), furniture=home(), route=passage())
    result = PlacementService(BadSolver(), NegativeCheck()).solve(problem, 1)
    assert result.status == Status.UNRESOLVED
    assert result.violations[0].objects == ("desk-1", "entrance")
    unavailable = PlacementService(BadSolver(), FailedCheck()).solve(problem, 1)
    assert unavailable.status == Status.UNRESOLVED
    assert unavailable.violations[0].code == "check_unavailable"


def test_layer_dependencies():
    restrictions = {
        "domain": {
            "spacefit.service",
            "spacefit.repository",
            "spacefit.adapters",
            "spacefit.transport",
        },
        "service": {"spacefit.repository", "spacefit.adapters", "spacefit.transport"},
        "repository": {"spacefit.transport", "spacefit.adapters", "fastapi"},
        "transport": {
            "spacefit.repository",
            "spacefit.adapters",
            "psycopg",
            "psycopg_pool",
            "boto3",
        },
    }
    for layer, forbidden in restrictions.items():
        if layer in {"domain", "service"}:
            forbidden |= {
                "fastapi",
                "httpx",
                "boto3",
                "psycopg",
                "psycopg_pool",
                "ortools",
                "uvicorn",
            }
        for path in (Path("spacefit") / layer).rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    assert node.level == 0 and node.module is not None, path
                    names = [node.module]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    continue
                for name in names:
                    assert not any(
                        name == item or name.startswith(item + ".") for item in forbidden
                    ), (path, name)
