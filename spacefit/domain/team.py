from datetime import datetime

from pydantic import Field

from spacefit.domain.catalog import Role
from spacefit.domain.collaboration import Email, Factor
from spacefit.domain.model import Identifier, Value


class NewMember(Email):
    role: Role


class Ticket(NewMember):
    id: Identifier
    expires_at: datetime


class Issued(Ticket):
    code: str = Field(repr=False)


class TeamList(Value):
    enabled: bool
    pending: tuple[Ticket, ...]


class Claim(Value):
    code: str = Field(pattern=r"^[a-zA-Z0-9_-]{32}$", repr=False)


class FirstInvite(Claim, Email):
    pass


class Confirm(Factor):
    id: Identifier


class Enrollment(Value):
    id: Identifier
    seed: str = Field(repr=False)
    qr: str = Field(repr=False)
