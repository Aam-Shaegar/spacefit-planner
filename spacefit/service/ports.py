from collections.abc import Iterator
from typing import Protocol

from spacefit.domain.model import FurnitureRevision, Layout, PlanRevision
from spacefit.domain.search import (
    Candidate,
    Extraction,
    Job,
    Problem,
    Scope,
    SearchBatch,
    SearchQuery,
    Unit,
    Versions,
)
from spacefit.domain.vision import Crop


class PlanRepository(Protocol):
    def get_revision(
        self, scope: Scope, revision: str, *, catalog: bool = False
    ) -> PlanRevision: ...
    def append(self, scope: Scope, plan: PlanRevision, expected: str | None) -> None: ...


class Catalog(Protocol):
    def available_units(self, scope: Scope, query: SearchQuery) -> tuple[Unit, ...]: ...


class SearchRepository(Protocol):
    def enqueue(
        self, scope: Scope, query: SearchQuery, key: str, acceptance: str | None = None
    ) -> str: ...
    def furniture(self, scope: Scope, revision: str) -> FurnitureRevision: ...
    def resume(self, job: Job) -> SearchBatch | None: ...
    def prepare(self, job: Job, batch: SearchBatch) -> None: ...
    def pause(self, job: Job, elapsed_ms: int, hits: int) -> None: ...
    def cached(self, scope: Scope, digest: str) -> Layout | None: ...
    def save_result(
        self, job: Job, layout: Layout, units: tuple[str, ...], versions: Versions, digest: str
    ) -> None: ...


class BlobStore(Protocol):
    def put(self, scope: Scope, key: str, data: bytes, content_type: str) -> None: ...
    def read_url(self, scope: Scope, key: str, ttl: int) -> str: ...
    def read(self, scope: Scope, key: str) -> bytes: ...
    def delete(self, scope: Scope, key: str) -> None: ...


class Extractor(Protocol):
    version: str

    def extract(
        self, scope: Scope, url: str, page: int, *, digest: str, crop: Crop
    ) -> Extraction: ...


class PlacementSolver(Protocol):
    version: str

    def propose(self, problem: Problem, deadline: float) -> Iterator[Candidate]: ...


class LayoutValidator(Protocol):
    version: str

    def check(self, problem: Problem, candidate: Candidate) -> Layout: ...
