from fastapi import APIRouter

from spacefit.domain.handoff import Handoff, HandoffRequest, Handoffs
from spacefit.domain.metrics import Monitor
from spacefit.domain.model import Identifier
from spacefit.domain.operations import (
    Event,
    EvidenceRecord,
    QualityReview,
    Rollout,
    RolloutStatus,
    Stopped,
    StopPublication,
)
from spacefit.domain.quality import QualityBatch
from spacefit.transport.catalog import Admin
from spacefit.transport.context import Services


def operations_routes(services: Services) -> APIRouter:
    router = APIRouter(prefix="/api/v1/admin")
    operations = services.operations

    @router.get("/handoffs")
    def permissions(scope: Admin) -> Handoffs:
        return services.handoffs.list_handoffs(scope)

    @router.post("/handoffs", status_code=201)
    def allow(body: HandoffRequest, scope: Admin) -> Handoff:
        services.accounts.throttle("handoff/" + scope.actor, 12)
        return services.handoffs.prepare_handoff(scope, body)

    @router.delete("/handoffs/{identifier}", status_code=204)
    def revoke(identifier: Identifier, scope: Admin) -> None:
        services.handoffs.revoke_handoff(scope, identifier)

    @router.get("/monitor")
    def dashboard(scope: Admin) -> Monitor:
        return services.telemetry.dashboard(scope)

    @router.post("/incidents/{identifier}/retry", status_code=204)
    def retry(identifier: Identifier, scope: Admin) -> None:
        services.telemetry.meter.retry(scope, identifier)

    @router.get("/models")
    def status(scope: Admin) -> RolloutStatus:
        return operations.status(scope)

    @router.put("/models")
    def change(body: Rollout, scope: Admin) -> Event:
        return operations.change(scope, body)

    @router.post("/evaluations", status_code=201)
    def submit(body: QualityBatch, scope: Admin) -> EvidenceRecord:
        services.accounts.throttle("quality/" + scope.actor, 10)
        return operations.submit(scope, body)

    @router.post("/evaluations/review")
    def review(body: QualityReview, scope: Admin) -> EvidenceRecord:
        return operations.repo.review(scope, body)

    @router.post("/publications/stop")
    def stop(body: StopPublication, scope: Admin) -> Stopped:
        return operations.repo.stop(scope, body)

    return router
