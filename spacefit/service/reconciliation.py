from collections.abc import Iterable
from typing import Literal

from spacefit.domain.reconciliation import (
    Appointment,
    Difference,
    PurchaseState,
    Reconciliation,
    Register,
)


def compare(local: Register, external: Register, issues: list[Difference]) -> Reconciliation:
    if local.org != external.org:
        raise ValueError("Разные организации")
    deltas = list(issues)

    def inspect(
        kind: Literal["crm", "payment"],
        ours: Iterable[Appointment | PurchaseState],
        theirs: Iterable[Appointment | PurchaseState],
    ) -> None:
        actual = {row.id: row for row in ours}
        expected = {row.id: row for row in theirs}
        for key in sorted(actual.keys() | expected.keys()):
            if actual.get(key) == expected.get(key):
                continue
            deltas.append(
                Difference(
                    kind=kind,
                    id=key,
                    reason="missing_local"
                    if key not in actual
                    else "missing_remote"
                    if key not in expected
                    else "mismatch",
                )
            )

    inspect("crm", local.appointments, external.appointments)
    inspect("payment", local.orders, external.orders)
    return Reconciliation(
        org=local.org,
        appointments=len(local.appointments),
        orders=len(local.orders),
        differences=tuple(deltas),
    )
