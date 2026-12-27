from hashlib import sha256
from time import monotonic
from typing import Protocol

from spacefit.domain.model import FurnitureRevision, PlanRevision, Status
from spacefit.domain.search import Job, Problem, Scope, SearchBatch, SearchQuery, Versions
from spacefit.domain.views import Progress, Snapshot, Started
from spacefit.domain.vision import Evidence
from spacefit.service.errors import Forbidden
from spacefit.service.placement import PlacementService
from spacefit.service.ports import Catalog, PlanRepository, SearchRepository


class SearchAccess(SearchRepository, Protocol):
    def progress(self, scope: Scope, identifier: str) -> Progress: ...
    def layout(self, scope: Scope, identifier: str) -> Snapshot: ...


class RevisionWriter(Protocol):
    def save_furniture(self, scope: Scope, furniture: FurnitureRevision) -> None: ...
    def append(
        self,
        scope: Scope,
        plan: PlanRevision,
        expected: str | None,
        *,
        asset_id: str | None = None,
        page: int | None = None,
        evidence: Evidence | None = None,
    ) -> None: ...


class SearchService:
    def __init__(self, repo: SearchAccess, writer: RevisionWriter):
        self.repo = repo
        self.writer = writer

    def start(
        self,
        scope: Scope,
        query: SearchQuery,
        key: str,
        complex_id: str | None = None,
        acceptance: str | None = None,
    ) -> Started:
        if complex_id:
            if query.plan_revisions or query.complex_id not in {None, complex_id}:
                raise Forbidden("Поиск ограничен жилым комплексом")
            query = query.model_copy(update={"complex_id": complex_id})
        return Started(id=self.repo.enqueue(scope, query, key, acceptance))

    def progress(self, scope: Scope, identifier: str) -> Progress:
        return self.repo.progress(scope, identifier)

    def layout(self, scope: Scope, identifier: str) -> Snapshot:
        return self.repo.layout(scope, identifier)

    def save(self, scope: Scope, furniture: FurnitureRevision) -> Started:
        self.writer.save_furniture(scope, furniture)
        return Started(id=furniture.id)


def cache_key(scope: Scope, problem: Problem, versions: Versions, deep: bool) -> str:
    fields = (
        scope.org,
        scope.project,
        problem.model_dump_json(),
        versions.model_dump_json(),
        str(deep),
    )
    return sha256("\0".join(fields).encode()).hexdigest()


class SearchWorker:
    def __init__(
        self,
        repo: SearchRepository,
        plans: PlanRepository,
        catalog: Catalog,
        engine: PlacementService,
    ):
        self.repo = repo
        self.plans = plans
        self.catalog = catalog
        self.engine = engine

    def run(self, job: Job) -> dict | None:
        start = monotonic()
        query = SearchQuery.model_validate(job.payload)
        scope = job.scope
        furniture = self.repo.furniture(scope, query.furniture_revision)
        batch = self.repo.resume(job)
        if batch is None:
            groups: dict[str, list[str]] = {plan: [] for plan in query.plan_revisions}
            if not query.plan_revisions:
                for unit in self.catalog.available_units(scope, query):
                    groups.setdefault(unit.plan_revision, []).append(unit.id)
            batch = SearchBatch(
                workset=tuple((plan, tuple(items)) for plan, items in groups.items())
            )
            self.repo.prepare(job, batch)
        hits = batch.cache_hits
        waiting = [pair for pair in batch.workset if pair[0] not in batch.done]
        for count, (revision, units) in enumerate(waiting, 1):
            plan = self.plans.get_revision(scope, revision, catalog=bool(units))
            problem = Problem(
                plan=plan, furniture=furniture, route=query.route, preferences=query.preferences
            )
            versions = Versions(
                extractor=plan.extractor,
                solver=self.engine.solver.version,
                validator=self.engine.validator.version,
            )
            digest = cache_key(scope, problem, versions, query.deep)
            layout = self.repo.cached(scope, digest)
            if layout is None:
                layout = self.engine.solve(problem, 8 if query.deep else 1.25)
            else:
                hits += 1
            self.repo.save_result(job, layout, units, versions, digest)
            first = not batch.verified and layout.status == Status.VERIFIED
            if (
                len(batch.workset) > 12
                and count < len(waiting)
                and (first or count >= 12 or monotonic() - start >= 0.35)
            ):
                self.repo.pause(job, batch.elapsed_ms + round(1000 * (monotonic() - start)), hits)
                return None
        return {
            "checked": len(batch.workset),
            "cacheHits": hits,
            "elapsedMs": batch.elapsed_ms + round(1000 * (monotonic() - start)),
        }
