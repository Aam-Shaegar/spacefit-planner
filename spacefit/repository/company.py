from base64 import b64encode

from spacefit.domain.calendar import INBOX
from spacefit.domain.catalog import Channels, Organization
from spacefit.domain.company import (
    ChangeSettings,
    CompanyProfile,
    CompanyState,
    Configuration,
    Experience,
)
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, audit, json_value
from spacefit.repository.notices import withdraw_notices
from spacefit.repository.staff import staff
from spacefit.service.errors import BadInput, Conflict, Missing


def current_settings(conn: Connection, scope: Scope, *, write: bool) -> Configuration:
    row = conn.execute(
        """SELECT name,domains,theme,tariff,channels,settings_version,experience
        FROM organizations WHERE id=%s AND enabled """
        + ("FOR UPDATE" if write else "FOR SHARE"),
        (scope.org,),
    ).fetchone()
    if not row:
        raise Missing("Организация отключена")
    staff(conn, scope, ("admin",))
    version = row.pop("settings_version")
    experience = Experience.model_validate(row.pop("experience"))
    return Configuration(
        version=version,
        profile=CompanyProfile(
            organization=Organization.model_validate(row), experience=experience
        ),
    )


def required_channels(conn: Connection, org: str) -> dict[str, list[str]]:
    crm = conn.execute(
        """SELECT channels->>'crm' AS channel FROM organizations WHERE id=%s
        UNION SELECT l.channel FROM leads l WHERE l.org=%s AND l.channel<>%s AND
        (l.erased_at IS NULL OR EXISTS(
        SELECT 1 FROM lead_events a JOIN events e ON (e.org,e.id)=(a.org,a.event_id)
        WHERE (a.org,a.lead_id)=(l.org,l.id) AND e.type='lead.withdraw' AND e.delivered_at IS NULL))
        ORDER BY channel""",
        (org, org, INBOX),
    )
    payments = conn.execute(
        """SELECT channels->>'payment' AS channel FROM organizations WHERE id=%s
        UNION SELECT channel FROM orders WHERE org=%s AND status IN ('pending','paid')
        ORDER BY channel""",
        (org, org),
    )
    return {
        "crm": [row["channel"] for row in crm if row["channel"]],
        "payments": [row["channel"] for row in payments if row["channel"]],
    }


def protect_channels(conn: Connection, org: str, current: Channels, target: Channels) -> None:
    if current.crm != target.crm:
        if conn.execute(
            "SELECT 1 FROM trials WHERE org=%s AND stopped_at IS NULL LIMIT 1", (org,)
        ).fetchone():
            raise BadInput("crm", "Остановите набор участников пилота перед сменой канала заявок")
        if (
            current.crm
            and conn.execute(
                """SELECT 1 FROM leads l WHERE l.org=%s AND l.channel=%s AND
            ((l.erased_at IS NULL AND l.stage IN ('requested','confirm_stock','confirmed'))
            OR EXISTS(SELECT 1 FROM lead_events a JOIN events e ON (e.org,e.id)=(a.org,a.event_id)
            JOIN jobs j ON (j.org,j.id)=(a.org,a.job)
            WHERE (a.org,a.lead_id)=(l.org,l.id) AND e.delivered_at IS NULL
            AND (j.state IN ('pending','running') OR (j.state='failed' AND l.revision=a.revision))
            AND (l.erased_at IS NULL OR e.type='lead.withdraw'))) LIMIT 1""",
                (org, current.crm),
            ).fetchone()
        ):
            raise BadInput(
                "crm", "Завершите открытые встречи и проверьте доставку заявок в прежнюю CRM"
            )
    if (
        current.payment
        and current.payment != target.payment
        and conn.execute(
            "SELECT 1 FROM orders WHERE org=%s AND channel=%s AND status='pending' LIMIT 1",
            (org, current.payment),
        ).fetchone()
    ):
        raise BadInput(
            "payment",
            "Дождитесь подтверждения или отмены незавершённых заказов у прежнего провайдера",
        )


def image_bytes(conn: Connection, org: str, digest: str) -> bytes:
    row = conn.execute(
        "SELECT png FROM company_images WHERE org=%s AND digest=%s", (org, digest)
    ).fetchone()
    if not row:
        raise BadInput("image", "Загрузите логотип этой организации")
    return bytes(row["png"])


def encoded_logo(conn: Connection, org: str, profile: CompanyProfile) -> str | None:
    digest = profile.experience.brand.logo
    return b64encode(image_bytes(conn, org, digest)).decode("ascii") if digest else None


def update_settings(
    conn: Connection, scope: Scope, current: Configuration, target: CompanyProfile
) -> Configuration:
    if current.profile == target:
        return current
    conn.execute(
        """INSERT INTO company_history(org,version,profile,replaced_by) VALUES(%s,%s,%s,%s)""",
        (scope.org, current.version, json_value(current.profile), scope.actor),
    )
    org = target.organization
    conn.execute(
        """UPDATE organizations SET name=%s,domains=%s,theme=%s,tariff=%s,channels=%s,
        experience=%s,settings_version=settings_version+1 WHERE id=%s""",
        (
            org.name,
            list(org.domains),
            json_value(org.theme),
            json_value(org.tariff),
            json_value(org.channels),
            json_value(target.experience),
            scope.org,
        ),
    )
    audit(conn, scope, "tenant.configure", scope.org)
    return Configuration(profile=target, version=current.version + 1)


def state_of(conn: Connection, org: str, current: Configuration) -> CompanyState:
    history = conn.execute(
        """SELECT version,profile #>> '{experience,brand,title}' AS title,replaced_at,replaced_by
        FROM company_history WHERE org=%s ORDER BY version DESC LIMIT 20""",
        (org,),
    ).fetchall()
    counts = conn.execute(
        """SELECT count(DISTINCT h.type_id) FILTER(WHERE h.published_id IS NOT NULL) AS published,
        count(*) FILTER(WHERE u.status='available' AND h.published_id IS NOT NULL) AS available,
        count(DISTINCT c.id) AS complexes,
        count(*) FILTER(WHERE u.status='available' AND h.published_id IS NOT NULL
        AND u.event_at < now() - interval '24 hours') AS stale
        FROM units u JOIN buildings b ON (b.org,b.id)=(u.org,u.building_id)
        JOIN complexes c ON (c.org,c.id)=(b.org,b.complex_id)
        JOIN plan_heads h ON h.org=u.org AND h.project='catalog' AND h.type_id=u.type_id
        WHERE u.org=%s AND c.active""",
        (org,),
    ).fetchone()
    assert counts
    return CompanyState(
        version=current.version,
        profile=current.profile,
        history=history,
        image=encoded_logo(conn, org, current.profile),
        **counts,
    )


class PgCompanies:
    def __init__(self, db: Database):
        self.db = db

    def state(self, scope: Scope) -> CompanyState:
        with self.db.transaction() as conn:
            return state_of(conn, scope.org, current_settings(conn, scope, write=False))

    def previous(self, scope: Scope, version: int) -> Configuration:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            row = conn.execute(
                "SELECT profile FROM company_history WHERE org=%s AND version=%s",
                (scope.org, version),
            ).fetchone()
            if not row:
                raise Missing("Версия настроек не найдена")
            profile = CompanyProfile.model_validate(row["profile"])
            return Configuration(
                version=version, profile=profile, image=encoded_logo(conn, scope.org, profile)
            )

    def save(self, scope: Scope, change: ChangeSettings, image: bytes | None) -> CompanyState:
        with self.db.transaction() as conn:
            current = current_settings(conn, scope, write=True)
            if current.version != change.expected_version:
                raise Conflict(str(current.version))
            protect_channels(
                conn,
                scope.org,
                current.profile.organization.channels,
                change.profile.organization.channels,
            )
            desk = change.profile.experience.booking.desk
            if (
                desk
                and not conn.execute(
                    """SELECT 1 FROM org_roles r JOIN people p ON p.id=r.actor
                WHERE r.org=%s AND r.actor=%s AND r.role IN ('admin','sales')
                AND p.verified_at IS NOT NULL AND p.email IS NOT NULL FOR SHARE OF r""",
                    (scope.org, desk),
                ).fetchone()
            ):
                raise BadInput(
                    "desk",
                    "Выберите действующего менеджера или администратора с подтверждённой почтой",
                )
            previous = current.profile.experience.booking
            if previous.desk and previous.desk != desk:
                withdraw_notices(conn, scope.org, desk=previous.desk)
            if previous.buyer_updates and not change.profile.experience.booking.buyer_updates:
                withdraw_notices(conn, scope.org, buyers=True)
            digest = change.profile.experience.brand.logo
            if image is not None:
                conn.execute(
                    "INSERT INTO company_images(org,digest,png) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
                    (scope.org, digest, image),
                )
            elif digest:
                image_bytes(conn, scope.org, digest)
            saved = update_settings(conn, scope, current, change.profile)
            return state_of(conn, scope.org, saved)

    def report_logo(self, org: str, digest: str) -> bytes:
        with self.db.transaction() as conn:
            return image_bytes(conn, org, digest)

    def logo(self, org: str, digest: str) -> bytes:
        with self.db.transaction() as conn:
            row = conn.execute(
                """SELECT i.png FROM company_images i JOIN organizations o ON o.id=i.org
                AND o.experience #>> '{brand,logo}' = i.digest
                WHERE o.enabled AND i.org=%s AND i.digest=%s""",
                (org, digest),
            ).fetchone()
            if not row:
                raise Missing("Логотип недоступен")
            return bytes(row["png"])
