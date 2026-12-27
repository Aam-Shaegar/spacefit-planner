import logging
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Event, Thread
from time import monotonic

from spacefit.adapters.inspector import ProcessInspector
from spacefit.adapters.partners import CrmClient
from spacefit.adapters.report import Report
from spacefit.bootstrap import (
    lead_service,
    mail_service,
    object_store,
    search_worker,
    vision_worker,
)
from spacefit.config import Settings
from spacefit.domain.search import Job
from spacefit.repository.company import PgCompanies
from spacefit.repository.db import Database, uid
from spacefit.repository.drawings import PgDrawings
from spacefit.repository.jobs import PgQueue
from spacefit.repository.management import PgManagement
from spacefit.repository.monitoring import PgMonitoring
from spacefit.repository.operations import PgOperations
from spacefit.repository.plans import PgPlanRepository
from spacefit.repository.projects import PgProjects
from spacefit.repository.search import PgSearchRepository
from spacefit.service.catalog import CatalogSync
from spacefit.service.drawings import DrawingImport
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing, Unavailable
from spacefit.service.visits import Delivery


class Worker:
    def __init__(self, db: Database, settings: Settings):
        self.queue = PgQueue(db)
        self.monitoring = PgMonitoring(db)
        self.operations = PgOperations(db)
        self.settings = settings
        self.search = search_worker(db)
        self.delivery = Delivery(
            lead_service(db, settings, mail_service(settings)), CrmClient(), settings.origin
        )
        self.store = object_store(settings)
        self.vision = vision_worker(db, settings, self.store) if self.store else None
        self.catalog = CatalogSync(PgManagement(db), PgPlanRepository(db))
        self.drawings = (
            DrawingImport(PgDrawings(db), self.store, ProcessInspector()) if self.store else None
        )
        self.layouts = PgSearchRepository(db)
        self.projects = PgProjects(db)
        self.companies = PgCompanies(db)
        self.report = Report(os.getenv("SPACEFIT_FONT"))

    def perform(self, job: Job) -> dict | None:
        if job.kind == "crm":
            return self.delivery.run(job)
        if job.kind == "search":
            return self.search.run(job)
        if job.kind == "resync":
            return self.catalog.repo.reconcile(job)
        if job.kind == "import":
            if job.payload["type"] == "csv":
                return self.catalog.import_csv(job)
            if job.payload["type"] == "zip" and self.drawings:
                return self.drawings.run(job)
        if not self.store:
            raise Unavailable("Не подключено S3")
        if job.kind == "extract" and self.vision:
            return self.vision.run(job)
        if job.kind == "purge":
            self.store.purge(job.scope)
            return {"deleted": True}
        if job.kind == "export":
            view = self.layouts.layout(job.scope, job.payload["layoutId"])
            logo = (
                self.companies.report_logo(job.scope.org, view.site.brand.logo)
                if view.site and view.site.brand.logo
                else None
            )
            data = self.report.render(view, logo)
            key = f"exports/{job.id}.pdf"
            self.queue.complete(
                job,
                {"bytes": len(data)},
                publish=partial(self.store.put, job.scope, key, data, "application/pdf"),
            )
            return None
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
            except Unavailable as exc:
                self.queue.fail(
                    job, type(exc).__name__, retry=job.kind != "extract" or job.attempt < 2
                )
            except Exception as exc:
                logging.error("job=%s kind=%s error=%s", job.id, job.kind, type(exc).__name__)
                self.queue.fail(job, type(exc).__name__)
            else:
                if result is not None:
                    self.queue.complete(job, result)
        except Conflict:
            logging.warning("lease_lost=%s", job.id)
        finally:
            done.set()
            thread.join(6)
        if job.kind == "extract" and job.payload.get("lane") == "canary":
            self.operations.protect(job.scope.org)
        return True

    def serve(self, kinds: tuple[str, ...], stop: Event) -> None:
        process = uid()

        def maintain() -> None:
            next_expiry = 0.0
            while not stop.is_set():
                try:
                    self.monitoring.heartbeat(process, kinds, self.settings.workers)
                    if "extract" in kinds:
                        self.operations.protect_pending()
                    if "purge" in kinds and monotonic() >= next_expiry:
                        self.projects.expire()
                        next_expiry = monotonic() + 60
                        self.monitoring.prune()
                except Exception as exc:
                    logging.error("maintenance=%s", type(exc).__name__)
                stop.wait(15)

        def loop() -> None:
            while not stop.is_set():
                try:
                    if not self.once(kinds):
                        stop.wait(0.15)
                except Exception as exc:
                    logging.error("queue=%s", type(exc).__name__)
                    stop.wait(2)

        with ThreadPoolExecutor(max_workers=self.settings.workers + 1) as pool:
            tasks = [
                pool.submit(maintain),
                *(pool.submit(loop) for _ in range(self.settings.workers)),
            ]
            for task in tasks:
                task.result()
