from spacefit.domain.operations import (
    Effects,
    Event,
    EvidenceRecord,
    PairStats,
    QualityReview,
    Rollout,
    RolloutStatus,
    Runtime,
    Stopped,
    StopPublication,
    Trial,
)
from spacefit.domain.quality import Quality, QualityBatch
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, Database, audit, json_value, uid
from spacefit.repository.evaluations import evidence, qualified, submit_evidence, verify_evidence
from spacefit.repository.staff import staff
from spacefit.repository.withdrawal import stop_publication, withdraw
from spacefit.service.operations import authorize_change


def lock(conn: Connection, scope: Scope) -> None:
    conn.execute("SELECT id FROM organizations WHERE id=%s FOR UPDATE", (scope.org,))
    staff(conn, scope, ("admin",))


def policy(conn: Connection, org: str) -> Trial:
    row = conn.execute(
        """SELECT revision,run_id,baseline,candidate,artifact,phase,sources,changed_at
        FROM model_policy WHERE org=%s""",
        (org,),
    ).fetchone()
    return Trial.model_validate(row) if row else Trial()


def comparison(conn: Connection, org: str, run_id: str | None) -> tuple[PairStats, ...]:
    rows = conn.execute(
        """WITH sample AS (
            SELECT coalesce(c.request->>'source','scan') AS source,c.summary AS candidate,b.summary AS baseline,
            (cj.state='complete' AND bj.state='complete') AS paired,
            (cj.state IN ('failed','cancelled') OR bj.state IN ('failed','cancelled')) AS failed,
            c.elapsed_ms-b.elapsed_ms AS difference
            FROM recognitions c JOIN recognitions b ON (b.org,b.project,b.id)=(c.org,c.project,c.original_id)
            JOIN jobs cj ON (cj.org,cj.project,cj.id)=(c.org,c.project,c.id)
            JOIN jobs bj ON (bj.org,bj.project,bj.id)=(b.org,b.project,b.id)
            WHERE c.org=%s AND c.lane='shadow' AND c.run_id=%s AND c.withdrawn_at IS NULL
        )
        SELECT source,count(*) FILTER(WHERE paired) AS pairs,count(*) FILTER(WHERE failed) AS failed,
        count(*) FILTER(WHERE NOT paired AND NOT failed) AS pending,
        count(*) FILTER(WHERE paired AND candidate IS DISTINCT FROM baseline) AS changed,
        count(*) FILTER(WHERE paired AND (candidate->>'rooms')::int < (baseline->>'rooms')::int) AS lost_rooms,
        round(avg(difference) FILTER(WHERE paired),1) AS slower_by_ms
        FROM sample GROUP BY source ORDER BY source""",
        (org, run_id),
    ).fetchall()
    return tuple(PairStats.model_validate(row) for row in rows)


def install(conn: Connection, scope: Scope, trial: Trial, reason: str) -> Event:
    effects = withdraw(conn, scope, trial, reason) if trial.phase == "primary" else Effects()
    args = (
        scope.org,
        trial.revision,
        trial.run_id,
        trial.baseline,
        trial.candidate,
        trial.artifact,
        trial.phase,
        list(trial.sources),
    )
    conn.execute(
        """INSERT INTO model_policy(org,revision,run_id,baseline,candidate,artifact,phase,sources)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(org) DO UPDATE SET revision=excluded.revision,run_id=excluded.run_id,baseline=excluded.baseline,
        candidate=excluded.candidate,artifact=excluded.artifact,phase=excluded.phase,sources=excluded.sources,
        changed_at=clock_timestamp()""",
        args,
    )
    event = conn.execute(
        """INSERT INTO model_changes(org,revision,run_id,baseline,candidate,artifact,phase,sources,actor,reason,effects)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING revision,run_id,baseline,candidate,phase,sources,reason,effects,changed_at""",
        (*args, scope.actor, reason, json_value(effects)),
    ).fetchone()
    audit(conn, scope, "model." + trial.phase, str(trial.revision))
    return Event.model_validate(event)


def revert(conn: Connection, org: str, trial: Trial, reason: str) -> Event:
    scope = Scope(org=org, project="catalog", actor="system-rollout")
    previous = trial.model_copy(update={"phase": "primary", "revision": trial.revision + 1})
    return install(conn, scope, previous, reason)


class PgOperations:
    def __init__(self, db: Database):
        self.db = db

    def status(self, scope: Scope, runtime: Runtime) -> RolloutStatus:
        with self.db.transaction() as conn:
            staff(conn, scope, ("admin",))
            current = policy(conn, scope.org)
            rows = conn.execute(
                """SELECT revision,phase,reason,run_id,baseline,candidate,sources,changed_at,effects
                FROM model_changes WHERE org=%s ORDER BY revision DESC LIMIT 50""",
                (scope.org,),
            ).fetchall()
            return RolloutStatus(
                runtime=runtime,
                policy=current,
                pairs=comparison(conn, scope.org, current.run_id),
                qualified=qualified(conn, scope.org, runtime.candidate, runtime.artifact),
                events=tuple(Event.model_validate(row) for row in rows),
                evaluations=evidence(conn, scope),
            )

    def change(self, scope: Scope, runtime: Runtime, command: Rollout) -> Event:
        with self.db.transaction() as conn:
            lock(conn, scope)
            current = policy(conn, scope.org)
            pairs = comparison(conn, scope.org, current.run_id)
            sources = qualified(conn, scope.org, runtime.candidate, runtime.artifact)
            next_trial = authorize_change(runtime, current, pairs, sources, command, uid())
            return install(conn, scope, next_trial, "operator")

    def submit(
        self, scope: Scope, digest: str, data: QualityBatch, metrics: tuple[Quality, ...]
    ) -> EvidenceRecord:
        with self.db.transaction() as conn:
            lock(conn, scope)
            return submit_evidence(conn, scope, digest, data, metrics)

    def review(self, scope: Scope, command: QualityReview) -> EvidenceRecord:
        with self.db.transaction() as conn:
            lock(conn, scope)
            previous = evidence(conn, scope, command.digest)
            record = verify_evidence(conn, scope, command)
            if previous[0].accepted is not None:
                return record
            current = policy(conn, scope.org)
            if (
                record.accepted
                and not record.synthetic
                and current.phase == "canary"
                and current.candidate == record.version
                and current.artifact == record.artifact
                and any(not row.passed and row.source in current.sources for row in record.metrics)
            ):
                revert(conn, scope.org, current, "quality")
            return record

    def stop(self, scope: Scope, command: StopPublication) -> Stopped:
        with self.db.transaction() as conn:
            lock(conn, scope)
            return stop_publication(conn, scope, command)

    def protect_pending(self) -> None:
        with self.db.transaction() as conn:
            rows = conn.execute("""SELECT org FROM model_policy WHERE phase='canary'""").fetchall()
        for row in rows:
            self.protect(row["org"])

    def protect(self, org: str) -> Event | None:
        with self.db.transaction() as conn:
            conn.execute("SELECT id FROM organizations WHERE id=%s FOR UPDATE", (org,))
            current = policy(conn, org)
            if current.phase != "canary":
                return None
            if conn.execute(
                """SELECT 1 FROM recognitions r JOIN jobs j USING(org,project,id)
                WHERE r.org=%s AND r.run_id=%s AND r.lane='canary' AND r.withdrawn_at IS NULL
                AND j.state='failed' AND j.error_code NOT IN ('BadInput','Forbidden','Missing') LIMIT 1""",
                (org, current.run_id),
            ).fetchone():
                return revert(conn, org, current, "inference")
            return None
