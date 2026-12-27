from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from spacefit.domain.operations import EvidenceRecord, QualityReview
from spacefit.domain.quality import Quality, QualityBatch, Source
from spacefit.domain.search import Scope
from spacefit.repository.db import Connection, audit
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


def evidence(
    conn: Connection, scope: Scope, digest: str | None = None
) -> tuple[EvidenceRecord, ...]:
    rows = conn.execute(
        """SELECT digest,version,artifact,protocol,synthetic,metrics,submitted_at,reviewed_at,accepted,
        submitted_by=%s AS mine FROM evaluations WHERE org=%s AND (%s::text IS NULL OR digest=%s)
        ORDER BY submitted_at DESC LIMIT 50""",
        (scope.actor, scope.org, digest, digest),
    ).fetchall()
    return tuple(EvidenceRecord.model_validate(row) for row in rows)


def qualified(
    conn: Connection, org: str, version: str | None, artifact: str | None
) -> tuple[Source, ...]:
    rows = conn.execute(
        """SELECT DISTINCT ON (m->>'source') m->>'source' AS source,(m->>'passed')::boolean AS passed
        FROM evaluations e CROSS JOIN LATERAL jsonb_array_elements(e.metrics) m
        WHERE e.org=%s AND e.version=%s AND e.artifact=%s AND NOT e.synthetic AND e.accepted
        ORDER BY m->>'source',submitted_at DESC,digest""",
        (org, version, artifact),
    ).fetchall()
    return tuple(row["source"] for row in rows if row["passed"])


def submit_evidence(
    conn: Connection, scope: Scope, digest: str, data: QualityBatch, metrics: tuple[Quality, ...]
) -> EvidenceRecord:
    existing = evidence(conn, scope, digest)
    if existing:
        return existing[0]
    keys = (scope.org, digest, data.version, data.artifact, data.synthetic)
    conn.execute(
        """INSERT INTO evaluations(org,digest,version,artifact,synthetic,protocol,metrics,submitted_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *keys,
            data.protocol,
            Jsonb([item.model_dump(by_alias=True) for item in metrics]),
            scope.actor,
        ),
    )
    try:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO evaluation_groups(org,digest,version,artifact,synthetic,instance,drawing,measurement)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                [(*keys, row.group, row.input, row.reference) for row in data.findings],
            )
    except UniqueViolation as error:
        raise BadInput(
            "findings", "Обмер, группа или файл уже вошли в проверку этой версии"
        ) from error
    audit(conn, scope, "quality.submit", digest)
    return evidence(conn, scope, digest)[0]


def verify_evidence(conn: Connection, scope: Scope, command: QualityReview) -> EvidenceRecord:
    records = evidence(conn, scope, command.digest)
    if not records:
        raise Missing("Проверка не найдена")
    row = records[0]
    if row.mine:
        raise Forbidden("Загрузивший обмеры не может их утвердить")
    if row.accepted is not None:
        if row.accepted != command.accept:
            raise Conflict(row.digest)
        return row
    conn.execute(
        """UPDATE evaluations SET accepted=%s,reviewed_by=%s,reviewed_at=clock_timestamp()
        WHERE org=%s AND digest=%s AND accepted IS NULL""",
        (command.accept, scope.actor, scope.org, command.digest),
    )
    if not command.accept:
        conn.execute(
            "DELETE FROM evaluation_groups WHERE org=%s AND digest=%s", (scope.org, command.digest)
        )
    audit(conn, scope, "quality.accept" if command.accept else "quality.reject", command.digest)
    return evidence(conn, scope, command.digest)[0]
