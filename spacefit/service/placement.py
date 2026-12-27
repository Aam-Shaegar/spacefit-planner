from time import monotonic

from spacefit.domain.model import Layout, Status, Violation
from spacefit.domain.proof import impossible
from spacefit.domain.search import Problem
from spacefit.service.errors import Unavailable
from spacefit.service.ports import LayoutValidator, PlacementSolver


def failure(problem: Problem, status: Status, issue: Violation) -> Layout:
    return Layout(
        plan_revision=problem.plan.id,
        furniture_revision=problem.furniture.id,
        status=status,
        violations=(issue,),
    )


def quality(layout: Layout) -> tuple[int, int]:
    if not layout.clearance_mm:
        return (-1, -1)
    return (layout.clearance_mm.lower_bound, layout.clearance_mm.nominal)


class PlacementService:
    def __init__(self, solver: PlacementSolver, validator: LayoutValidator):
        self.solver = solver
        self.validator = validator

    def solve(self, problem: Problem, seconds: float) -> Layout:
        if not problem.plan.checked or not problem.plan.rooms:
            return failure(
                problem,
                Status.MEASURE,
                Violation(
                    code="unchecked", message="Обведите комнату и проверьте масштаб по двум осям."
                ),
            )
        proof = impossible(problem)
        if proof:
            return failure(problem, Status.CONFLICT, proof)
        deadline = monotonic() + seconds
        best: Layout | None = None
        rejected: Layout | None = None
        try:
            for candidate in self.solver.propose(problem, deadline):
                if monotonic() >= deadline:
                    break
                result = self.validator.check(problem, candidate)
                if result.status == Status.VERIFIED:
                    if (
                        result.positions != candidate.positions
                        or result.plan_revision != problem.plan.id
                        or result.furniture_revision != problem.furniture.id
                        or result.clearance_mm is None
                        or result.clearance_mm.lower_bound < problem.route.width_mm
                    ):
                        raise Unavailable("Неполный ответ проверки")
                    return result
                if result.status == Status.MEASURE:
                    if best is None or quality(result) > quality(best):
                        best = result
                elif rejected is None or quality(result) > quality(rejected):
                    rejected = result
                if all(item.fixed for item in problem.furniture.items):
                    return result
        except Unavailable:
            return failure(
                problem,
                Status.UNRESOLVED,
                Violation(code="check_unavailable", message="Проверка прервана. Повторите поиск."),
            )
        if best:
            return best
        if rejected:
            return Layout(
                plan_revision=problem.plan.id,
                furniture_revision=problem.furniture.id,
                status=Status.UNRESOLVED,
                positions=rejected.positions,
                violations=rejected.violations,
                clearance_mm=rejected.clearance_mm,
                trajectory=rejected.trajectory,
            )
        return failure(
            problem,
            Status.UNRESOLVED,
            Violation(code="limit", message="Решение не найдено. Запустите углублённый поиск."),
        )
