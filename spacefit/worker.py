import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread

from spacefit.bootstrap import search_worker
from spacefit.config import Settings
from spacefit.domain.search import Job
from spacefit.repository.db import Database
from spacefit.repository.jobs import PgQueue
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing


class Worker:
    def __init__(self, db: Database, settings: Settings):
        self.queue = PgQueue(db)
        self.settings = settings
        self.search = search_worker(db)

    def perform(self, job: Job) -> dict:
        if job.kind == "search":
            return self.search.run(job)
        raise BadInput("kind", "Нет обработчика задания")

    def heartbeat(self, job: Job, done: Event) -> None:
        while not done.wait(20):
            try:
                self.queue.extend(job)
            except Conflict:
                return

    def once(self, kinds: tuple[str, ...]) -> bool:
        job = self.queue.claim(kinds)
        if not job:
            return False
        done = Event()
        thread = Thread(target=self.heartbeat, args=(job, done), daemon=True)
        thread.start()
        try:
            try:
                result = self.perform(job)
            except (BadInput, Forbidden, Missing) as exc:
                self.queue.fail(job, type(exc).__name__, retry=False)
            except Exception as exc:
                logging.error("job=%s kind=%s error=%s", job.id, job.kind, type(exc).__name__)
                self.queue.fail(job, type(exc).__name__)
            else:
                self.queue.complete(job, result)
        except Conflict:
            logging.warning("lease_lost=%s", job.id)
        finally:
            done.set()
            thread.join(6)
        return True

    def serve(self, kinds: tuple[str, ...], stop: Event) -> None:
        def loop() -> None:
            while not stop.is_set():
                try:
                    if not self.once(kinds):
                        stop.wait(0.15)
                except Exception as exc:
                    logging.error("queue=%s", type(exc).__name__)
                    stop.wait(2)

        with ThreadPoolExecutor(max_workers=self.settings.workers) as pool:
            list(pool.map(lambda _: loop(), range(self.settings.workers)))
