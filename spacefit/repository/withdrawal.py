from spacefit.domain.operations import Effects, Stopped, StopPublication, Trial
from spacefit.domain.search import Scope
from spacefit.domain.vision import Assignment, ExtractRequest
from spacefit.repository.db import Connection, audit, uid
from spacefit.repository.management import invalidate
from spacefit.repository.vision import schedule
from spacefit.service.errors import Conflict, Missing


def quarantine(conn: Connection, scope: Scope, plan: str, reason: str) -> tuple[bool, int]:
    keys = scope.org, scope.project, plan
    head = conn.execute(
        """SELECT h.type_id,h.published_id FROM plan_revisions p JOIN plan_heads h USING(org,project,type_id)
        WHERE p.org=%s AND p.project=%s AND p.id=%s FOR UPDATE OF h""",
        keys,
    ).fetchone()
    if not head:
        raise Missing("План недоступен")
    conn.execute(
        """INSERT INTO plan_stops(org,project,plan_id,reason,actor) VALUES(%s,%s,%s,%s,%s)
           ON CONFLICT DO NOTHING""",
        (*keys, reason, scope.actor),
    )
    audit(conn, scope, "plan.stop", plan)
    if scope.project != "catalog" or head["published_id"] != plan:
        conn.execute(
            "UPDATE layouts SET stale=true WHERE org=%s AND plan_project=%s AND plan_id=%s", keys
        )
        return False, 0
    conn.execute(
        "UPDATE plan_heads SET published_id=NULL WHERE org=%s AND project=%s AND type_id=%s",
        (scope.org, scope.project, head["type_id"]),
    )
    revision = uid()
    conn.execute("UPDATE organizations SET catalog_revision=%s WHERE id=%s", (revision, scope.org))
    return True, invalidate(conn, scope.org, plan, revision)


def stop_publication(conn: Connection, scope: Scope, command: StopPublication) -> Stopped:
    row = conn.execute(
        "SELECT catalog_revision FROM organizations WHERE id=%s FOR UPDATE", (scope.org,)
    ).fetchone()
    if not row or command.expected_catalog != row["catalog_revision"]:
        raise Conflict(row["catalog_revision"] if row else None)
    if not conn.execute(
        "SELECT 1 FROM plan_heads WHERE org=%s AND project='catalog' AND published_id=%s",
        (scope.org, command.plan_id),
    ).fetchone():
        raise Missing("План уже снят с публикации или не найден")
    _, count = quarantine(conn, scope, command.plan_id, "operator")
    result = conn.execute(
        "SELECT catalog_revision FROM organizations WHERE id=%s", (scope.org,)
    ).fetchone()
    assert result
    return Stopped(revision=result["catalog_revision"], recalculations=count)


def withdraw(conn: Connection, scope: Scope, trial: Trial, reason: str) -> Effects:
    assert trial.baseline and trial.candidate and trial.run_id
    keys = scope.org, trial.run_id, trial.candidate
    conn.execute(
        """UPDATE jobs j SET state='cancelled',finished_at=now(),lease=NULL,error_code='Withdrawn'
        FROM recognitions r WHERE (r.org,r.project,r.id)=(j.org,j.project,j.id)
        AND r.org=%s AND r.run_id=%s AND r.version=%s AND r.lane IN ('shadow','canary')
        AND j.state IN ('pending','running')""",
        keys,
    )
    conn.execute(
        """DELETE FROM meter_holds m USING recognitions r
        WHERE m.org=r.org AND m.job=r.id AND r.org=%s AND r.run_id=%s AND r.version=%s""",
        keys,
    )
    rows = conn.execute(
        """UPDATE recognitions r SET withdrawn_at=now() FROM projects p
        WHERE (p.org,p.id)=(r.org,r.project) AND r.org=%s AND r.run_id=%s AND r.version=%s
        AND r.lane IN ('shadow','canary') AND r.withdrawn_at IS NULL
        RETURNING r.id,r.project,r.operation,r.request,r.lane,p.owner_id,
        (p.expires_at IS NULL OR p.expires_at>now()) AS active""",
        keys,
    ).fetchall()
    rechecks = stopped = unpublished = recalculations = 0
    for row in sorted(rows, key=lambda r: (r["project"], r["id"])):
        project = scope.model_copy(update={"project": row["project"]})
        audit(conn, project, "recognition.revoke", row["id"])
        if row["lane"] != "canary":
            continue
        if row["active"]:
            replacement = schedule(
                conn,
                project.model_copy(update={"actor": row["owner_id"]}),
                ExtractRequest.model_validate(row["request"]),
                Assignment(version=trial.baseline, lane="recheck", original_id=row["id"]),
                row["operation"],
                trial.run_id,
            )
            audit(conn, project, "recognition.recheck", replacement)
            rechecks += 1
        plans = conn.execute(
            """UPDATE plan_checks SET training_allowed=false WHERE org=%s AND project=%s AND recognition_id=%s
            RETURNING plan_id""",
            (scope.org, row["project"], row["id"]),
        ).fetchall()
        for item in plans:
            plan = item["plan_id"]
            conn.execute(
                """UPDATE annotation_reviews SET state='withdrawn',geometry=NULL
                WHERE org=%s AND project=%s AND plan_id=%s""",
                (scope.org, project.project, plan),
            )
            hidden, count = quarantine(conn, project, plan, reason)
            stopped += 1
            unpublished += int(hidden)
            recalculations += count
    return Effects(
        withdrawn=len(rows),
        rechecks=rechecks,
        stopped=stopped,
        unpublished=unpublished,
        recalculations=recalculations,
    )
