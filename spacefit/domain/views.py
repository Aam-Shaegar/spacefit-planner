from datetime import datetime
from typing import Literal

from pydantic import Field

from spacefit.domain.catalog import Role
from spacefit.domain.company import PublicSite
from spacefit.domain.model import (
    FurnitureRevision,
    Identifier,
    Layout,
    PlanRevision,
    RouteRequirement,
    Status,
    Value,
    Violation,
    Width,
)
from spacefit.domain.search import SearchQuery, Unit, Versions


class ProjectInfo(Value):
    id: Identifier
    name: str
    role: Literal["owner", "editor", "viewer"]
    expires_at: datetime | None = None


class SessionInfo(Value):
    site: PublicSite | None = None
    actor: Identifier
    org: Identifier
    name: str
    catalog_revision: Identifier
    projects: tuple[ProjectInfo, ...]
    email: str | None = None
    role: Role | None = None
    elevated: bool = False
    elevated_until: datetime | None = None
    staff_invited: bool = False
    recognition_enabled: bool = False
    widget_complex: Identifier | None = None
    variant: Literal["standard", "widget"] | None = None
    participant: Identifier | None = Field(default=None, exclude=True)
    theme: dict = {}
    credits: int = 0


class Started(Value):
    id: Identifier


class SearchCard(Value):
    plan_revision: Identifier
    unit_ids: tuple[Identifier, ...]
    units: tuple[Unit, ...]
    status: Status
    layout_id: Identifier
    clearance_mm: Width | None
    versions: Versions
    title: str
    area: float
    violations: tuple[Violation, ...]


class Progress(Value):
    id: Identifier
    state: Literal["pending", "running", "failed", "complete", "cancelled"]
    replacement_id: Identifier | None = None
    query: SearchQuery
    checked: int
    total: int
    results: tuple[SearchCard, ...]
    error: str | None = None


class Snapshot(Layout):
    site: PublicSite | None = None
    id: Identifier
    versions: Versions
    plan: PlanRevision
    furniture: FurnitureRevision
    route: RouteRequirement
    stale: bool
    created_at: datetime
    units: tuple[Unit, ...]
    search_id: Identifier
