import pytest

from scripts.load import evaluate
from spacefit.config import Settings
from spacefit.domain.search import SearchQuery
from spacefit.example import passage
from spacefit.repository.db import Database, migrate
from spacefit.repository.identity import PgIdentity
from spacefit.repository.jobs import PgQueue
from spacefit.repository.search import PgSearchRepository
from spacefit.repository.seed import seed
from spacefit.service.identity import authorize
from spacefit.worker import Worker


def test_percentile_boundary_counts_19_not_18_or_mean():
    results = [{"client": i, "firstMs": 5000.0} for i in range(20)]
    results[0]["firstMs"] = 5000.001
    assert evaluate(results)["passed"]
    results[1]["firstMs"] = 5000.001
    results[2]["firstMs"] = 1
    assert not evaluate(results)["passed"]
    with pytest.raises(ValueError):
        evaluate(results[:19])


@pytest.mark.integration
def test_sf10_workers_rotate_after_first_card_and_keep_snapshot(schema):
    migrate(schema)
    db = Database(schema)
    try:
        seed(db, 24)
        settings = Settings(schema, "http://127.0.0.1:51880", "north")
        worker = Worker(db, settings)
        queue = PgQueue(db)
        repo = PgSearchRepository(db)
        requests = []
        for i in range(2):
            info = PgIdentity(db).guest("north", "user" + str(i))
            scope = authorize(info, None)
            query = SearchQuery(
                catalog_revision="north-42", furniture_revision="home-7", route=passage()
            )
            requests.append((scope, repo.enqueue(scope, query, "one")))
        for index in range(2):
            assert worker.once(("search",))
            progress = repo.progress(*requests[index])
            assert progress.state == "pending" and progress.total == 24 and progress.checked == 1
            assert progress.results[0].status == "verified"
        with db.transaction() as conn:
            conn.execute("UPDATE units SET status='sold' WHERE type_id='p18'")
            assert conn.execute("SELECT max(attempt) n FROM jobs").fetchone() == {"n": 0}
        lost = queue.claim(("search",), 0)
        assert lost is not None and lost.id == requests[0][1]
        for _ in range(60):
            if not worker.once(("search",)):
                break
        for scope, key in requests:
            report = repo.progress(scope, key)
            assert report.checked == report.total == 24
            assert report.state == "complete" and len(report.results) == 23
            assert not any(row.plan_revision == "p18-4" for row in report.results)
        with db.transaction() as conn:
            assert conn.execute("SELECT count(*) n FROM layouts").fetchone() == {"n": 48}
            assert conn.execute("SELECT max(attempt) n FROM jobs").fetchone() == {"n": 2}
    finally:
        db.close()
