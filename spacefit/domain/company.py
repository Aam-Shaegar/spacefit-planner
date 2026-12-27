from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, EmailStr, Field, field_validator

from spacefit.domain.calendar import Booking
from spacefit.domain.catalog import Organization, Theme, valid_origin
from spacefit.domain.model import FurnitureRevision, Identifier, Item, Name, Value


class Brand(Value):
    title: str = Field(default="SpaceFit", min_length=1, max_length=48)
    subtitle: str = Field(default="", max_length=140)
    logo: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    website: str | None = Field(default=None, max_length=512)
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9][0-9 ()-]{4,29}$")
    support_email: EmailStr | None = None
    privacy_url: str | None = Field(default=None, max_length=512)
    terms_url: str | None = Field(default=None, max_length=512)
    time_zone: str = Field(default="UTC", min_length=1, max_length=64)

    @field_validator("time_zone")
    @classmethod
    def zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Укажите часовой пояс из базы IANA") from exc
        return value

    @field_validator("title", "subtitle")
    @classmethod
    def printable(cls, value: str) -> str:
        if value and not value.isprintable():
            raise ValueError("Уберите переносы строк и служебные символы")
        return value

    @field_validator("website", "terms_url", "privacy_url")
    @classmethod
    def public_page(cls, value: str | None) -> str | None:
        if value is not None:
            url = urlsplit(value)
            if (
                not value.startswith("https://")
                or not value.isprintable()
                or any(c in value for c in "\\ <>\"'")
                or url.query
                or not url.netloc
            ):
                raise ValueError("Укажите постоянную HTTPS-ссылку на открытую страницу")
            valid_origin(f"https://{url.netloc}")
        return value


class StarterItem(Value):
    kind: Literal["sofa", "desk", "bed", "closet", "table", "other"]
    name: Name
    width_mm: int = Field(strict=True, ge=10, le=100_000)
    depth_mm: int = Field(strict=True, ge=10, le=100_000)
    front_mm: int = Field(strict=True, ge=0, le=100_000, default=0)
    margin_mm: int = Field(strict=True, ge=0, le=100_000, default=50)

    @field_validator("name")
    @classmethod
    def printable(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Укажите название без переноса строки")
        return value


class SearchDefaults(Value):
    city: str = Field(default="", max_length=128)
    width_mm: int = Field(default=800, strict=True, ge=100, le=5000)
    items: tuple[StarterItem, ...] | None = Field(default=None, min_length=1, max_length=24)

    def kit(self, version: int) -> FurnitureRevision | None:
        if self.items is None:
            return None
        return FurnitureRevision(
            id=f"starter-{version}",
            items=tuple(
                Item(id=f"item-{i}", rotations=(0, 90, 180, 270), **item.model_dump())
                for i, item in enumerate(self.items, 1)
            ),
        )


class Experience(Value):
    booking: Booking = Field(
        default=Booking(),
        json_schema_extra={
            "default": Booking().model_dump(
                mode="json", by_alias=True, exclude={"desk", "buyer_updates", "capacity"}
            )
        },
    )
    brand: Brand = Brand()
    defaults: SearchDefaults = SearchDefaults()


class PublicSite(Value):
    org: Identifier
    brand: Brand
    primary: str
    width_mm: int
    city: str

    @classmethod
    def build(cls, org: str, theme: dict, experience: dict) -> "PublicSite":
        settings = Experience.model_validate(experience)
        return cls(
            org=org,
            brand=settings.brand,
            primary=Theme.model_validate(theme).primary,
            width_mm=settings.defaults.width_mm,
            city=settings.defaults.city,
        )


class CompanyProfile(Value):
    organization: Organization
    experience: Experience


class Configuration(Value):
    profile: CompanyProfile
    version: int
    image: str | None = None


class Appearance(Value):
    version: Literal[1]
    brand: Brand
    theme: Theme
    defaults: SearchDefaults
    image: str | None = Field(default=None, min_length=1, max_length=1_398_104)

    @field_validator("brand")
    @classmethod
    def portable(cls, brand: Brand) -> Brand:
        if brand.logo is not None:
            raise ValueError("Для переноса приложите файл логотипа")
        return brand


class ChangeSettings(Value):
    profile: CompanyProfile
    expected_version: int = Field(ge=0, strict=True)
    image: str | None = Field(default=None, min_length=1, max_length=1_398_104)


class PreviousSettings(Value):
    version: int
    title: str
    replaced_at: AwareDatetime
    replaced_by: Identifier


class CompanyState(Configuration):
    history: tuple[PreviousSettings, ...]
    published: int
    available: int
    complexes: int
    stale: int


class Setup(CompanyState):
    inbox_ready: bool = False
    crm: tuple[Identifier, ...]
    payment: tuple[Identifier, ...]
    storage: bool
    email: bool
    recognition: bool
    development: bool
