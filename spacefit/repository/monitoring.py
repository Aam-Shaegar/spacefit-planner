from spacefit.domain.metrics import BOUNDS, Monitor
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, audit
from spacefit.repository.staff import staff
from spacefit.service.errors import Conflict
from spacefit.service.monitoring import Bucket

RETRYABLE = """
SELECT j.id, j.finished_at AS failed_at, j.error_code AS code,
    CASE WHEN j.kind='purge' THEN 'purge' WHEN j.kind='crm' THEN 'withdraw' ELSE 'recheck' END AS kind
FROM jobs j
WHERE j.org=%s AND j.state='failed' AND (
    (j.kind='purge' AND NOT EXISTS(SELECT 1 FROM projects p WHERE (p.org,p.id)=(j.org,j.project)))
    OR (j.kind='crm' AND EXISTS(
        SELECT 1 FROM lead_events a JOIN events e ON (e.org,e.id)=(a.org,a.event_id)
        WHERE a.org=j.org AND a.job=j.id AND e.type='lead.withdraw' AND e.delivered_at IS NULL))
    OR (j.kind='extract' AND EXISTS(
        SELECT 1 FROM recognitions r WHERE (r.org,r.project,r.id)=(j.org,j.project,j.id)
        AND r.lane='recheck' AND r.withdrawn_at IS NULL))
)
"""


def endpoints(conn: Connection, org: str) -> list[dict]:
    return conn.execute(
        """WITH grouped AS(
        SELECT operation,upper_ms,sum(samples) AS n,
            coalesce(sum(samples) FILTER(WHERE category=4),0) AS clients,
            coalesce(sum(samples) FILTER(WHERE category=5),0) AS errors
        FROM http_measurements WHERE org=%s AND recorded_at>=now()-interval '24 hours'
        GROUP BY operation,upper_ms
        ), bucket AS (
        SELECT *,sum(n) OVER (PARTITION BY operation ORDER BY upper_ms) AS part,
        sum(n) OVER (PARTITION BY operation) AS total FROM grouped
        )
        SELECT operation,sum(n) AS requests,sum(clients) AS client_errors,sum(errors) AS server_errors,
        nullif(min(upper_ms) FILTER(WHERE part*100>=95*total),%s) AS p95_upper_ms
        FROM bucket GROUP BY operation ORDER BY sum(errors) DESC,sum(n) DESC,operation""",
        (org, BOUNDS[-1] + 1),
    ).fetchall()


def queues(conn: Connection, org: str) -> list[dict]:
    return conn.execute(
        """WITH kinds AS (SELECT unnest(ARRAY['search','extract','import','export','purge','crm','resync']) AS kind)
        SELECT k.kind,
            count(*) FILTER(WHERE j.state='pending' AND j.ready_at<=now()) AS pending,
            count(*) FILTER(WHERE j.state='running') AS running,
            count(*) FILTER(WHERE j.state='pending' AND j.ready_at>now()) AS scheduled,
            coalesce(floor(extract(epoch FROM now()-min(j.ready_at) FILTER(
                WHERE j.state IN ('pending','running') AND j.ready_at<=now()))),0) AS age_seconds,
            count(*) FILTER(WHERE j.state='failed' AND j.finished_at>=now()-interval '24 hours') AS failed,
            count(*) FILTER(WHERE j.state='complete' AND j.finished_at>=now()-interval '24 hours') AS finished,
            (SELECT coalesce(sum(concurrency),0) FROM worker_heartbeat w
                WHERE k.kind=ANY(w.kinds) AND observed_at>=now()-interval '45 seconds') AS workers,
            percentile_disc(0.95) WITHIN GROUP (ORDER BY round(extract(epoch FROM j.started_at-j.created_at)*1000))
                FILTER(WHERE j.started_at>=now()-interval '24 hours') AS delay_p95_ms
        FROM kinds k LEFT JOIN jobs j ON k.kind=j.kind AND j.org=%s
        AND (j.state IN ('pending','running') OR j.finished_at>=now()-interval '24 hours')
        GROUP BY k.kind ORDER BY k.kind""",
        (org,),
    ).fetchall()


def models(conn: Connection, org: str) -> list[dict]:
    return conn.execute(
        """WITH inputs AS (
            SELECT coalesce(r.request->>'source',CASE WHEN a.mime='application/pdf' THEN 'pdf' ELSE 'scan' END) AS source,
            r.version,r.lane,r.created_at>=now()-interval '7 days' AS recent, j.state,r.elapsed_ms,
            coalesce((r.summary->>'warnings')::int,0)>0 AS warned,
            (r.summary->>'widthPx')::int AS width,
            c.corrected
            FROM recognitions r JOIN jobs j USING(org,project,id)
            JOIN assets a ON (a.org,a.project,a.id)=(r.org,r.project,r.asset_id)
            LEFT JOIN LATERAL (
                SELECT bool_or(c.corrected) AS corrected FROM plan_checks c
                WHERE (c.org,c.project,c.recognition_id)=(r.org,r.project,r.id)
            ) c ON true
            WHERE r.org=%s AND r.created_at>=now()-interval '35 days' AND j.state IN ('complete','failed')
        )
        SELECT source,version,lane,count(*) FILTER(WHERE recent) AS inputs,
        count(*) FILTER(WHERE recent AND state='failed') AS failed,
        count(*) FILTER(WHERE recent AND warned) AS warnings,
        percentile_disc(0.95) WITHIN GROUP (ORDER BY elapsed_ms) FILTER(WHERE recent) AS p95_ms,
        count(corrected) FILTER(WHERE recent) AS reviewed,count(*) FILTER(WHERE recent AND corrected) AS corrected,
        count(*) FILTER(WHERE NOT recent) AS reference_count,
        count(*) FILTER(WHERE NOT recent AND warned) AS reference_warnings,
        avg(width) FILTER(WHERE recent) AS width_px,avg(width) FILTER(WHERE NOT recent) AS reference_width_px
        FROM inputs GROUP BY source,version,lane ORDER BY source,version,lane""",
        (org,),
    ).fetchall()


class PgMonitoring:
    def __init__(self, db: Database):
        self.db = db

    def record(self, batch: str, rows: dict[Bucket, int]) -> None:
        with self.db.transaction() as conn, conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO http_measurements(org,batch,operation,category,upper_ms,recorded_at,samples)
                VALUES(%s,%s,%s,%s,%s,to_timestamp(%s),%s) ON CONFLICT DO NOTHING""",
                [
                    (org, batch, operation, category, bound, minute * 60, count)
                    for (org, operation, category, bound, minute), count in rows.items()
                ],
            )

    def heartbeat(self, process: str, kinds: tuple[str, ...], workers: int) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO worker_heartbeat(process_id,kinds,concurrency) VALUES(%s,%s,%s)
                ON CONFLICT(process_id) DO UPDATE SET observed_at=now()""",
                (process, list(kinds), workers),
            )

    def prune(self) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM worker_heartbeat WHERE observed_at<now()-interval '1 day'")
            conn.execute("""DELETE FROM http_measurements WHERE ctid IN
               (SELECT ctid FROM http_measurements WHERE recorded_at<now()-interval '90 days' LIMIT 10000)""")

    def retry(self, scope: Scope, job: str) -> None:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            incident = conn.execute(
                RETRYABLE + " AND j.id=%s FOR UPDATE OF j", (scope.org, job)
            ).fetchone()
            if not incident:
                raise Conflict(job)
            conn.execute(
                """UPDATE jobs SET state='pending',ready_at=clock_timestamp(),lease=NULL,attempt=0,
                error_code=NULL,finished_at=NULL WHERE org=%s AND id=%s""",
                (scope.org, job),
            )
            audit(conn, scope, "incident.retry", job)

    def dashboard(self, scope: Scope) -> Monitor:
        org = scope.org
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            card = conn.execute(
                """SELECT count(*) AS requests,count(s.first_verified) AS answered,
                count(*) FILTER(WHERE s.first_verified<=j.created_at+interval '5 seconds') AS on_time,
                percentile_disc(0.95) WITHIN GROUP (ORDER BY ceil(extract(epoch FROM s.first_verified-j.created_at)*1000)) AS p95_ms
                FROM jobs j JOIN searches s USING(org,project,id) WHERE j.org=%s AND j.created_at>=now()-interval '24 hours'""",
                (org,),
            ).fetchone()
            money = conn.execute(
                """SELECT s.period,s.compute+s.storage+s.review+s.support AS operating, s.received,
                (SELECT count(*) FROM ledger l WHERE l.org=s.org AND l.period=s.period AND l.kind='plan') AS inputs
                FROM statements s WHERE s.org=%s ORDER BY s.period DESC LIMIT 1""",
                (org,),
            ).fetchone()
            pending = conn.execute(
                """SELECT now() AS measured_at,count(*) AS alert_crm
                FROM lead_events a JOIN leads l ON (l.org,l.id,l.revision)=(a.org,a.lead_id,a.revision)
                JOIN jobs j ON (j.org,j.id)=(a.org,a.job)
                WHERE a.org=%s AND j.state='failed' AND l.erased_at IS NULL""",
                (org,),
            ).fetchone()
            assert pending
            return Monitor.model_validate(
                {
                    **pending,
                    "searches": card,
                    "statement": money,
                    "endpoints": endpoints(conn, org),
                    "queue": queues(conn, org),
                    "models": models(conn, org),
                    "incidents": conn.execute(
                        RETRYABLE + " ORDER BY j.finished_at LIMIT 100", (org,)
                    ).fetchall(),
                }
            )
