import pytest
from pydantic import ValidationError

from spacefit.domain.reconciliation import Appointment, PurchaseState, Register
from spacefit.service.reconciliation import compare


def test_reconcile_both_directions_and_changed_amount_without_contact_fields():
    item = Appointment(
        id="booking",
        channel="sales",
        revision=1,
        stage="confirmed",
        appointment_id="slot",
        withdrawn=False,
    )
    order = PurchaseState(
        id="receipt", channel="store", provider_id="pay", amount=1500, currency="RUB", status="paid"
    )
    local = Register(version=1, org="north", orders=(order,), appointments=(item,))
    assert not compare(local, local, []).differences
    remote = Register(
        version=1,
        org="north",
        orders=(order.model_copy(update={"amount": 1700}),),
        appointments=(item.model_copy(update={"id": "extra"}),),
    )
    report = compare(local, remote, [])
    assert [(d.kind, d.id, d.reason) for d in report.differences] == [
        ("crm", "booking", "missing_remote"),
        ("crm", "extra", "missing_local"),
        ("payment", "receipt", "mismatch"),
    ]
    assert "slot" not in report.model_dump_json()
    with pytest.raises(ValueError):
        compare(local, remote.model_copy(update={"org": "other"}), [])
    with pytest.raises(ValidationError):
        Register(version=1, org="north", orders=(order, order), appointments=())
    with pytest.raises(ValidationError):
        Appointment.model_validate({**item.model_dump(), "email": "guest@example.com"})


@pytest.mark.integration
def test_same_order_ids_do_not_cross_organizations_and_ledger_is_checked(db, schema):
    from spacefit.repository.reconciliation import registers

    with db.transaction() as conn:
        for tenant, actor in (("north", "alice"), ("other", "bob")):
            conn.execute(
                """INSERT INTO orders(org,id,actor,channel,sku,amount,currency,quantity,request_key,status,provider_id)
                VALUES(%s,'same',%s,'store','starter',1500,'RUB',2,'key','paid','identical')""",
                (tenant, actor),
            )
            conn.execute(
                """INSERT INTO payment_receipts(org,channel,event_id,order_id,fingerprint,status,occurred_at)
                VALUES(%s,'store','receipt','same','check','paid',now())""",
                (tenant,),
            )
        conn.execute("""INSERT INTO ledger(org,account,kind,operation,units)
            VALUES('north','alice','purchase','same',2),('other','bob','purchase','same',1)""")
    north, ok = registers(schema, "north")
    other, bad = registers(schema, "other")
    assert len(north.orders) == len(other.orders) == 1
    assert not ok and len(bad) == 1 and bad[0].reason == "ledger"
    with db.transaction() as conn:
        conn.execute("UPDATE orders SET status='refunded' WHERE org='north'")
        conn.execute("""INSERT INTO payment_receipts(org,channel,event_id,order_id,fingerprint,status,occurred_at)
                VALUES('north','store','reversed','same','other','refunded',now())""")
    assert registers(schema, "north")[1][0].reason == "ledger"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO ledger(org,account,kind,operation,units) VALUES('north','alice','refund','same',-2)"
        )
    assert not registers(schema, "north")[1]
    with pytest.raises(ValueError):
        registers(schema, "unrelated")
