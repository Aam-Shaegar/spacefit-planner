from secrets import randbelow

from spacefit.domain.search import Scope, Unit
from spacefit.domain.views import SessionInfo
from spacefit.domain.widget import (
    Campaign,
    Choice,
    PilotMode,
    TrialBoard,
    TrialConfig,
    TrialCost,
    WidgetRequest,
    allocate,
)
from spacefit.repository.catalog import units
from spacefit.repository.db import Connection, access, audit, uid
from spacefit.repository.identity import guest_session
from spacefit.repository.pilot import TRIAL_SELECT, PgPilot
from spacefit.repository.staff import staff
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def allowed(conn: Connection, org: str, complex_id: str, parent: str) -> bool:
    return bool(
        conn.execute(
            """SELECT 1 FROM organizations o JOIN complexes c ON c.org=o.id WHERE o.id=%s AND o.enabled
        AND %s=ANY(o.domains) AND c.id=%s AND c.active FOR SHARE OF c FOR KEY SHARE OF o""",
            (org, parent, complex_id),
        ).fetchone()
    )


def assign(conn: Connection, org: str, complex_id: str, visitor: str) -> str | None:
    trial = conn.execute(
        """SELECT id,target_per_arm FROM trials WHERE org=%s AND complex_id=%s AND stopped_at IS NULL FOR UPDATE""",
        (org, complex_id),
    ).fetchone()
    if not trial:
        prior = conn.execute(
            """SELECT p.id FROM participants p JOIN trials t ON (t.org,t.id)=(p.org,p.trial)
            WHERE t.org=%s AND t.complex_id=%s AND p.visitor_hash=%s
            AND p.assigned_at + t.window_days * interval '24 hours' >now()
            ORDER BY p.assigned_at DESC LIMIT 1""",
            (org, complex_id, visitor),
        ).fetchone()
        return str(prior["id"]) if prior else None
    key = org, trial["id"]
    existing = conn.execute(
        "SELECT id FROM participants WHERE org=%s AND trial=%s AND visitor_hash=%s", (*key, visitor)
    ).fetchone()
    if existing:
        return str(existing["id"])
    sizes = conn.execute(
        """SELECT count(*) FILTER(WHERE variant='standard') AS standard, count(*) FILTER(WHERE variant='widget') AS widget
        FROM participants WHERE org=%s AND trial=%s""",
        key,
    ).fetchone()
    assert sizes
    variant = allocate(sizes["standard"], sizes["widget"], trial["target_per_arm"], randbelow)
    if not variant:
        return None
    identifier = uid()
    conn.execute(
        "INSERT INTO participants(org,trial,id,visitor_hash,variant) VALUES(%s,%s,%s,%s,%s)",
        (*key, identifier, visitor, variant),
    )
    return identifier


def check_choice(conn: Connection, scope: Scope, choice: Choice, info: SessionInfo) -> Unit:
    access(conn, scope, True)
    if not conn.execute(
        """SELECT u.id FROM units u JOIN plan_heads h USING(org,project,type_id)
        JOIN buildings b ON (b.org,b.id)=(u.org,u.building_id)
        JOIN complexes c ON (c.org,c.id)=(b.org,b.complex_id)
        WHERE u.org=%s AND u.id=%s FOR SHARE OF u,h,b,c""",
        (scope.org, choice.unit_id),
    ).fetchone():
        raise Missing("Проверьте квартиру и организацию")
    current = units(conn, scope.org, identifiers=[choice.unit_id], complex_id=info.widget_complex)
    if not current:
        raise BadInput("unitId", "Квартира больше не доступна. Обновите предложения.")
    unit = current[0]
    if info.variant == "standard":
        if choice.layout_id or not info.widget_complex:
            raise Forbidden("В стандартном каталоге нет расчётов")
    else:
        if (
            not choice.layout_id
            or not conn.execute(
                """SELECT 1 FROM layouts l WHERE l.org=%s AND l.project=%s AND l.id=%s AND l.plan_project='catalog'
            AND NOT l.stale AND l.plan_id=%s AND %s=ANY(l.unit_ids) FOR SHARE OF l""",
                (scope.org, scope.project, choice.layout_id, unit.plan_revision, unit.id),
            ).fetchone()
        ):
            raise Missing("Расчёт недоступен. Повторите подбор для этой квартиры.")
    return unit


class PgWidgets(PgPilot):
    def pilot_mode(self, org: str, complex_id: str, parent: str) -> PilotMode:
        with self.db.transaction() as conn:
            if not allowed(conn, org, complex_id, parent):
                raise Forbidden("Встраивание для этого сайта отключено")
            trial = conn.execute(
                """SELECT t.stopped_at, t.target_per_arm, count(p.id) AS assigned,
                max(p.assigned_at) + t.window_days * interval '24 hours' > now() AS observing
                FROM trials t LEFT JOIN participants p ON (p.org,p.trial)=(t.org,t.id)
                WHERE t.org=%s AND t.complex_id=%s AND
                (t.stopped_at IS NULL OR t.stopped_at + t.window_days * interval '24 hours' > now())
                GROUP BY t.org,t.id ORDER BY t.stopped_at DESC NULLS FIRST, t.started_at DESC LIMIT 1""",
                (org, complex_id),
            ).fetchone()
            if not trial:
                return "off"
            if trial["stopped_at"] is None:
                return "enroll" if trial["assigned"] < 2 * trial["target_per_arm"] else "resume"
            return "resume" if trial["observing"] else "off"

    def open(self, request: WidgetRequest, token: str, visitor: str | None) -> SessionInfo:
        with self.db.transaction() as conn:
            if not allowed(conn, request.org, request.complex_id, request.parent):
                raise Forbidden("Доступ к комплексу закрыт")
            person = assign(conn, request.org, request.complex_id, visitor) if visitor else None
            return guest_session(
                conn, request.org, token, request.complex_id, request.parent, person
            )

    def listings(self, scope: Scope, complex_id: str) -> tuple[Unit, ...]:
        with self.db.transaction() as conn:
            access(conn, scope)
            return units(conn, scope.org, complex_id=complex_id)

    def choose(self, scope: Scope, choice: Choice, info: SessionInfo) -> None:
        with self.db.transaction() as conn:
            check_choice(conn, scope, choice, info)
            conn.execute(
                """INSERT INTO selections(org,project,id,participant,unit_id,layout_id) VALUES(%s,%s,%s,%s,%s,%s)""",
                (
                    scope.org,
                    scope.project,
                    uid(),
                    info.participant,
                    choice.unit_id,
                    choice.layout_id,
                ),
            )

    def dashboard(self, scope: Scope) -> TrialBoard:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            return TrialBoard(
                complexes=conn.execute(
                    """SELECT c.id,c.name,c.city,c.active,count(u.id) AS units FROM complexes c
                    LEFT JOIN buildings b ON (b.org,b.complex_id)=(c.org,c.id)
                    LEFT JOIN units u ON (u.org,u.building_id)=(b.org,b.id) AND u.status='available'
                    WHERE c.org=%s GROUP BY c.org,c.id ORDER BY c.name""",
                    (scope.org,),
                ).fetchall(),
                trials=conn.execute(
                    TRIAL_SELECT + "GROUP BY t.org,t.id ORDER BY t.started_at DESC",
                    (scope.org,),
                ).fetchall(),
            )

    def start(self, scope: Scope, campaign: Campaign, config: TrialConfig) -> str:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            if not conn.execute(
                """SELECT 1 FROM complexes c JOIN organizations o ON o.id=c.org
                WHERE c.org=%s AND c.id=%s AND c.active AND o.enabled AND cardinality(o.domains)>0
                AND o.channels->>'crm' IS NOT NULL AND NOT coalesce((o.experience #>> '{booking,internal}')::boolean,false)
                FOR SHARE OF c,o""",
                (scope.org, campaign.complex_id),
            ).fetchone():
                raise BadInput(
                    "complexId", "Выберите активный комплекс и разрешите сайт в настройках"
                )
            if conn.execute(
                """SELECT 1 FROM trials t JOIN participants p ON (p.org,p.trial)=(t.org,t.id)
                WHERE t.org=%s AND t.complex_id=%s AND t.stopped_at IS NOT NULL AND p.assigned_at+t.window_days*interval '24 hours'>now() LIMIT 1""",
                (scope.org, campaign.complex_id),
            ).fetchone():
                raise BadInput("complexId", "Сначала дождитесь конца наблюдения предыдущего пилота")
            identifier = uid()
            if not conn.execute(
                """INSERT INTO trials(org,id,complex_id,actor,target_per_arm,baseline,uplift,window_days,benchmark)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                (
                    scope.org,
                    identifier,
                    campaign.complex_id,
                    scope.actor,
                    config.target_per_arm,
                    config.baseline,
                    config.uplift,
                    config.window_days,
                    campaign.benchmark,
                ),
            ).fetchone():
                raise Conflict(campaign.complex_id)
            audit(conn, scope, "trial.start", identifier)
            return identifier

    def stop(self, scope: Scope, trial: str) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            if not conn.execute(
                "UPDATE trials SET stopped_at=now() WHERE org=%s AND id=%s AND stopped_at IS NULL RETURNING id",
                (scope.org, trial),
            ).fetchone():
                raise Missing("Нет действующего эксперимента")
            audit(conn, scope, "trial.stop", trial)

    def costs(self, scope: Scope, trial: str, data: TrialCost) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            if not conn.execute(
                "UPDATE trials SET benchmark=%s,expense=%s WHERE org=%s AND id=%s RETURNING id",
                (data.benchmark, data.expense, scope.org, trial),
            ).fetchone():
                raise Missing("Неизвестный эксперимент")
            audit(conn, scope, "trial.cost", trial)
