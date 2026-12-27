from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field, StrictBool

from spacefit.domain.assets import Asset
from spacefit.domain.model import (
    FurnitureRevision,
    Identifier,
    Name,
    PlanRevision,
    Status,
    Value,
    Width,
)


class ProjectName(Value):
    name: Name


class Email(Value):
    email: EmailStr


class LoginEmail(Email):
    keep_draft: StrictBool = False


class Invitation(Email):
    role: Literal["viewer", "editor"]


class MagicToken(Value):
    token: str = Field(min_length=36, max_length=96)


class Factor(Value):
    code: str = Field(pattern="^[0-9]{6}$")


class PlanEdit(Value):
    plan: PlanRevision
    expected: Identifier | None = None
    asset_id: Identifier | None = None
    page: int | None = Field(default=None, ge=0, lt=80)
    confirmed: bool = False


class Note(Value):
    layout_id: Identifier
    object_id: Identifier
    body: str = Field(min_length=1, max_length=1000)


class Comment(Note):
    id: Identifier
    actor: Identifier
    created_at: datetime


class ShareRequest(Value):
    layout_id: Identifier
    hours: int = Field(ge=1, le=168, default=24)


class Shared(Value):
    id: Identifier
    url: str
    expires_at: datetime


class ShareInfo(Value):
    id: Identifier
    layout_id: Identifier
    expires_at: datetime


class Record(Value):
    id: Identifier
    search_id: Identifier
    title: str
    plan_id: Identifier
    clearance_mm: Width | None
    status: Status
    stale: bool
    created_at: datetime


class Workspace(Value):
    plans: tuple[PlanRevision, ...]
    furniture: tuple[FurnitureRevision, ...]
    layouts: tuple[Record, ...]
    comments: tuple[Comment, ...]
    shares: tuple[ShareInfo, ...]
    assets: tuple[Asset, ...]


class JobInfo(Value):
    id: Identifier
    kind: str
    state: str
    error: str | None = None
    output: dict | None = None
