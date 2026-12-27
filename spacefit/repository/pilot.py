from spacefit.domain.pilot import Analysis, Cohort, analyse
from spacefit.domain.search import Scope
from spacefit.domain.widget import Trial
from spacefit.repository.db import Database
from spacefit.repository.staff import staff
from spacefit.service.errors import Missing

TRIAL_SELECT = """SELECT t.id,t.complex_id,t.started_at,t.stopped_at,t.target_per_arm,t.baseline,t.uplift,t.window_days,t.benchmark,t.expense,
    count(*) FILTER(WHERE p.variant='standard') AS standard,count(*) FILTER(WHERE p.variant='widget') AS widget
    FROM trials t LEFT JOIN participants p ON (p.org,p.trial)=(t.org,t.id)
    WHERE t.org=%s """


class PgPilot:
    def __init__(self, db: Database):
        self.db = db

    def analysis(self, scope: Scope, trial: str) -> Analysis:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            header = conn.execute(
                TRIAL_SELECT + "AND t.id=%s GROUP BY t.org,t.id", (scope.org, trial)
            ).fetchone()
            if not header:
                raise Missing("Пилот не найден")
            config = Trial.model_validate(header)
            conn.execute("SET LOCAL enable_nestloop = off")
            rows = conn.execute(
                """WITH windows AS (
                  SELECT org,id,variant,assigned_at,assigned_at + %s * interval '24 hours' AS deadline
                  FROM participants WHERE org=%s AND trial=%s
                ), totals AS (
                  SELECT p.variant,p.id,bool_or(l.crm_visit_at>=p.assigned_at AND l.crm_visit_at<p.deadline) AS visited,
                    count(*) FILTER(WHERE l.stage='cancelled') AS stops,
                    count(*) FILTER(WHERE l.complaint) AS claims,coalesce(sum(l.minutes),0) AS spent
                  FROM windows p LEFT JOIN leads l ON (l.org,l.participant)=(p.org,p.id)
                    AND l.created_at>=p.assigned_at AND l.created_at<p.deadline
                  WHERE p.deadline<=now() GROUP BY p.variant,p.id
                )
                SELECT variant,count(*) AS observed,count(*) FILTER(WHERE visited) AS attended,
                sum(stops) AS cancelled,sum(claims) AS complaints,sum(spent) AS minutes
                FROM totals GROUP BY variant""",
                (config.window_days, scope.org, trial),
            ).fetchall()
            counts = {row.pop("variant"): Cohort.model_validate(row) for row in rows}
            return analyse(config, counts.get("standard", Cohort()), counts.get("widget", Cohort()))
