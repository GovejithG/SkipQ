import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import utc_now
from app.main import create_app
from app.models import CheckoutAttempt, PaymentWebhookEvent, Shop
from app.modules.auth_rbac.schemas import GatewaySettings
from app.modules.order_pricing_engine.models import CommerceEvent, PaymentRecord, RefundJob
from app.modules.payment_webhooks.providers import GatewayError, MockGateway, RazorpayGateway, signature
from app.modules.payment_webhooks.reconcile import run_once

from test_auth import BASE, BROWSER, OTHER, SHOP, client, context, enroll, owner_headers  # noqa: F401


def prepare_shop(client, role="CASHIER", **prices):
    owner = owner_headers(client)
    response = client.post("/api/admin/menu", headers=owner, json={
        "labels": {"en-IN": "Tea"}, "aliases": ["chai"], "modifiers": ["no sugar"],
        "unit_price_paise": 101, "parcel_price_paise": 5, "tax_bps": 500, **prices,
    })
    assert response.status_code == 201, response.text
    staff_id, _ = enroll(client, owner, role=role)
    assert client.post("/api/pos/auth/login", json={
        "staff_id": staff_id, "shop_id": SHOP, "pin": "2846",
    }).status_code == 200
    qr = client.post("/api/admin/customer-qr", headers=owner, json={}).json()
    claims = parse_qs(urlsplit(qr["url"]).query)
    assert client.post("/api/order/session", json={
        "shop_id": SHOP, "exp": int(claims["exp"][0]), "sig": claims["sig"][0],
    }).status_code == 200
    return owner, response.json()["item_id"]


def draft(client, item_id, quantity=1):
    response = client.post("/api/order/orders", json={
        "items": [{"item_id": item_id, "quantity": quantity, "modifiers": ["no sugar"], "takeaway": True}],
    })
    assert response.status_code == 201, response.text
    return response.json()


def start_checkout(client, order, method="UPI", key="checkout-test"):
    return client.post(
        f"/api/order/orders/{order['order_id']}/checkout",
        json={"version": order["version"], "method": method},
        headers={"Idempotency-Key": key},
    )


def after_checkout(client, order_id, action, body, key):
    return client.post(
        f"/api/pos/orders/{order_id}/{action}", json=body, headers={"Idempotency-Key": key},
    )


def capture_event(context, order_id, *, amount=None):
    settings, engine = context
    with Session(engine) as db:
        attempt = db.scalar(sa.select(CheckoutAttempt).where(CheckoutAttempt.order_id == order_id))
        shop = db.get(Shop, SHOP)
        gateway = MockGateway(shop, settings)
        msg = {
            "account_id": gateway.account_id, "event": "qr_code.credited",
            "payload": {
                "qr_code": {"entity": {"id": attempt.qr_id}},
                "payment": {"entity": {
                    "id": "mock_pay_" + attempt.id, "amount": amount or attempt.amount_paise,
                    "currency": "INR", "method": "upi", "status": "captured", "captured": True,
                }},
            },
        }
        body = json.dumps(msg).encode()
        return f"/api/webhooks/mock/{shop.webhook_endpoint_key}", body, signature(gateway.secret, body)


def send_credit(client, request, event_id, supplied_signature=None):
    endpoint, body, secret_signature = request
    return client.post(endpoint, content=body, headers={
        "x-razorpay-event-id": event_id,
        "x-razorpay-signature": secret_signature if supplied_signature is None else supplied_signature,
    })


def test_integer_quote_stock_etag_and_price_changes(client):
    owner, item = prepare_shop(client)
    menu = client.get("/api/order/menu")
    assert menu.json()["items"][0]["aliases"] == ["chai"]
    assert client.get("/api/order/menu", headers={"If-None-Match": menu.headers["etag"]}).status_code == 304
    original = draft(client, item)
    assert [original[key] for key in ("subtotal_paise", "parcel_paise", "tax_paise", "total_paise")] == [101, 5, 5, 111]
    assert draft(client, item, quantity=16)["sanity_flag"]
    assert not draft(client, item, quantity=15)["sanity_flag"]
    invalid = client.post("/api/order/orders", json={"items": [{
        "item_id": item, "quantity": 1, "modifiers": ["free"],
    }]})
    assert invalid.status_code == 422
    plus_tax = client.patch(f"/api/admin/menu/{item}", headers=owner, json={
        "unit_price_paise": 100, "parcel_price_paise": 0, "tax_bps": 150,
    })
    assert plus_tax.status_code == 200, plus_tax.text
    assert start_checkout(client, original).status_code == 409
    assert draft(client, item)["total_paise"] == 102
    assert client.patch(f"/api/pos/menu/{item}/stock", json={"in_stock": False}).status_code == 200
    assert client.get("/api/order/menu", headers={"If-None-Match": menu.headers["etag"]}).status_code == 200
    assert start_checkout(client, original, method="CASH").status_code == 409


def test_catalog_and_draft_stay_in_the_session_shop(client):
    owner, item = prepare_shop(client)
    other_owner = owner_headers(client, OTHER)
    category_path = "/api/admin/menu/categories"
    response = client.post(category_path, headers=owner, json={"name": "  Pastries  "})
    assert response.status_code == 201
    category = response.json()
    assert category["name"] == "Pastries"
    assert client.post(category_path, headers=owner, json={"name": "pastries"}).status_code == 409
    assert client.post(category_path, json={"name": "Custards"}).status_code in (401, 403)
    assert client.get("/api/admin/menu", headers=other_owner).json()["categories"] == []
    assigned = client.patch(f"/api/admin/menu/{item}", headers=owner, json={"category": category["id"]})
    assert assigned.status_code == 200 and assigned.json()["category"] == category["id"]
    assert client.post("/api/admin/menu", headers=other_owner, json={
        "labels": {"en-IN": "Foreign pastry"}, "unit_price_paise": 300, "category": category["id"],
    }).status_code == 422
    assert client.patch(f"/api/admin/menu/{item}", headers=other_owner,
                        json={"unit_price_paise": 1000}).status_code == 404
    foreign = client.post("/api/admin/menu", headers=other_owner, json={
        "labels": {"en-IN": "Tea from elsewhere"}, "unit_price_paise": 300,
    }).json()["item_id"]
    menu = client.get("/api/order/menu").json()
    assert [row["item_id"] for row in menu["items"]] == [item]
    assert menu["categories"] == [category]
    assert client.post("/api/order/orders", json={"items": [{"item_id": foreign, "quantity": 1}]}).status_code == 409


def test_cash_queue_role_and_safe_idempotency(client, context):
    _, item = prepare_shop(client)
    order = draft(client, item)
    response = start_checkout(client, order, method="CASH")
    assert response.status_code == 200, response.text
    awaiting = response.json()
    assert awaiting["token_number"] is None
    order_id = awaiting["order_id"]
    assert client.get("/api/pos/queue").json()["cash_approvals"][0]["order_id"] == order_id
    payload = {"version": awaiting["version"], "amount_paise": awaiting["total_paise"]}
    assert after_checkout(client, order_id, "cash-approval", {**payload, "amount_paise": 1},
                          "wrong-amount").status_code == 409
    success = after_checkout(client, order_id, "cash-approval", payload, "approve")
    assert success.status_code == 200, success.text
    assert success.json()["token_number"] == 1
    assert after_checkout(client, order_id, "cash-approval", payload, "approve").json() == success.json()
    assert after_checkout(client, order_id, "cash-approval", {**payload, "amount_paise": 1},
                          "approve").status_code == 409
    queue = client.get("/api/pos/queue").json()
    assert queue["cash_approvals"] == [] and queue["orders"][0]["order_id"] == order_id
    with context[1].connect() as db:
        events = db.scalars(sa.select(CommerceEvent.event_type).order_by(CommerceEvent.position)).all()
    assert events == ["cash_approval.requested", "order.paid"]


def test_kitchen_cannot_approve_cash(client):
    _, item = prepare_shop(client, role="KITCHEN")
    awaiting = start_checkout(client, draft(client, item), method="CASH").json()
    assert client.get("/api/pos/queue").json()["cash_approvals"] == []
    assert after_checkout(client, awaiting["order_id"], "cash-approval", {
        "version": awaiting["version"], "amount_paise": awaiting["total_paise"],
    }, "forbidden").status_code == 403


def cancel_cash(client, order, key="cancel"):
    return client.post(f"/api/order/orders/{order['order_id']}/cancel-cash", json={
        "version": order["version"],
    }, headers={"Idempotency-Key": key})


def test_cancel_cash_requires_ownership_and_closes_pos_request(client, context):
    owner, item = prepare_shop(client)
    awaiting = start_checkout(client, draft(client, item), method="CASH").json()
    claims = parse_qs(urlsplit(client.post("/api/admin/customer-qr", headers=owner, json={}).json()["url"]).query)
    with TestClient(create_app(context[0]), base_url=BASE, headers=BROWSER) as outsider:
        assert outsider.post("/api/order/session", json={
            "shop_id": SHOP, "exp": int(claims["exp"][0]), "sig": claims["sig"][0],
        }).status_code == 200
        assert cancel_cash(outsider, awaiting).status_code == 404

    cancelled = cancel_cash(client, awaiting)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "VOIDED"
    assert cancelled.json()["token_number"] is None
    assert cancel_cash(client, awaiting).json() == cancelled.json()
    assert client.get("/api/pos/queue").json()["cash_approvals"] == []
    approval = {"version": cancelled.json()["version"], "amount_paise": awaiting["total_paise"]}
    assert after_checkout(client, awaiting["order_id"], "cash-approval", approval, "too-late").status_code == 409
    upi = start_checkout(client, draft(client, item), key="upi").json()
    assert cancel_cash(client, upi, key="cancel-upi").status_code == 409


def test_cash_approval_and_cancellation_have_one_winner(client, context):
    _, item = prepare_shop(client)
    awaiting = start_checkout(client, draft(client, item), method="CASH").json()
    approval = {"version": awaiting["version"], "amount_paise": awaiting["total_paise"]}
    with ThreadPoolExecutor(max_workers=2) as workers:
        cancel = workers.submit(cancel_cash, client, awaiting)
        approve = workers.submit(after_checkout, client, awaiting["order_id"], "cash-approval", approval, "approve")
        outcomes = [cancel.result(), approve.result()]
    assert sorted(response.status_code for response in outcomes) == [200, 409]
    settled = outcomes[1].status_code == 200
    with context[1].connect() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(PaymentRecord)) == int(settled)
    status = client.get(f"/api/order/orders/{awaiting['order_id']}").json()
    assert status["status"] == ("PAID" if settled else "VOIDED")
    assert status["token_number"] == (1 if settled else None)


def test_signed_mock_qr_polling_is_not_settlement(client, context, monkeypatch):
    _, item = prepare_shop(client)
    original = draft(client, item)
    assert client.post(f"/api/order/orders/{original['order_id']}/checkout", json={
        "version": original["version"], "method": "UPI",
    }).status_code == 422
    response = start_checkout(client, original)
    assert response.status_code == 200, response.text
    awaiting = response.json()
    order_id = awaiting["order_id"]
    assert awaiting["qr"]["display_url"].startswith("data:image/svg+xml;base64,")
    assert start_checkout(client, original).json()["qr"] == awaiting["qr"]
    assert start_checkout(client, original, "CASH").status_code == 409
    monkeypatch.setattr(MockGateway, "credited", lambda *args: True)
    status = client.get(f"/api/order/orders/{order_id}?refresh_payment=true").json()
    assert status["payment_verification"] == "CREDIT_REPORTED"
    assert status["token_number"] is None
    signed = capture_event(context, order_id)
    assert send_credit(client, signed, "bad_sig", supplied_signature="0" * 64).status_code == 401
    assert client.get(f"/api/order/orders/{order_id}").json()["token_number"] is None
    simulated = client.post(f"/api/pos/demo/orders/{order_id}/simulate-credit")
    assert simulated.status_code == 200, simulated.text
    assert simulated.json()["outcome"] == "SETTLED"
    assert send_credit(client, signed, "provider_duplicate").json()["outcome"] == "DUPLICATE_PAYMENT"
    settled = client.get(f"/api/order/orders/{order_id}").json()
    assert settled["token_number"] == 1 and settled["qr"] is None
    with context[1].connect() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(PaymentRecord)) == 1
        assert db.scalar(sa.select(sa.func.count()).select_from(CommerceEvent)
                         .where(CommerceEvent.event_type == "order.paid")) == 1


def test_mismatched_and_late_credits_refund_without_reopening_orders(client, context):
    _, item = prepare_shop(client)
    settings, engine = context
    first = start_checkout(client, draft(client, item), key="mismatch").json()
    second = start_checkout(client, draft(client, item), key="late").json()
    wrong = capture_event(context, first["order_id"], amount=first["total_paise"] + 1)
    assert send_credit(client, wrong, "amount_mismatch").json()["outcome"] == "AMOUNT_MISMATCH"
    assert client.get(f"/api/order/orders/{first['order_id']}").json()["token_number"] is None

    with engine.begin() as db:
        db.execute(sa.update(CheckoutAttempt).where(CheckoutAttempt.order_id == second["order_id"]).values(
            created_at=utc_now() - timedelta(minutes=6), expires_at=utc_now() - timedelta(minutes=1),
        ))
    signed = capture_event(context, second["order_id"])
    assert send_credit(client, signed, "late_credit").json()["outcome"] == "LATE_CREDIT"
    expired = client.get(f"/api/order/orders/{second['order_id']}").json()
    assert expired["status"] == "VOIDED" and expired["void_reason"] == "QR_EXPIRED"
    assert expired["token_number"] is None and expired["qr"] is None
    with Session(engine) as db:
        assert run_once(db, settings) == {"expired": 0, "closed": 1, "refunds_updated": 2}
        assert run_once(db, settings) == {"expired": 0, "closed": 0, "refunds_updated": 0}
        assert db.scalars(sa.select(RefundJob.status)).all() == ["COMPLETED", "COMPLETED"]


def test_verified_concurrent_credits_and_void_keep_one_token(client, context):
    _, item = prepare_shop(client)
    settings, engine = context
    awaiting = start_checkout(client, draft(client, item)).json()
    order_id = awaiting["order_id"]
    signed = capture_event(context, order_id)
    with ThreadPoolExecutor(max_workers=4) as workers:
        outcomes = list(workers.map(
            lambda index: send_credit(client, signed, f"concurrent_{index}").json()["outcome"], range(4)
        ))
    assert sorted(outcomes) == ["DUPLICATE_PAYMENT"] * 3 + ["SETTLED"]
    assert send_credit(client, signed, "concurrent_0").json()["outcome"] == outcomes[0]
    paid = client.get(f"/api/order/orders/{order_id}").json()
    void = after_checkout(client, order_id, "void", {
        "version": paid["version"], "reason": "Customer cancellation",
    }, "void-order")
    assert void.status_code == 200, void.text
    assert void.json()["token_number"] == 1
    with Session(engine) as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(PaymentWebhookEvent)) == 4
        assert run_once(db, settings)["refunds_updated"] == 1


def test_downtime_restores_draft_for_cash_without_creating_a_qr(client, context, monkeypatch):
    _, item = prepare_shop(client)
    order = draft(client, item)
    monkeypatch.setattr(MockGateway, "upi_available", lambda _: False)
    unavailable = start_checkout(client, order, key="downtime")
    assert unavailable.status_code == 503
    assert start_checkout(client, order, key="downtime").status_code == 503
    current = client.get(f"/api/order/orders/{order['order_id']}").json()
    assert current["status"] == "DRAFT"
    assert start_checkout(client, current, "CASH", "cash-fallback").status_code == 200
    with context[1].connect() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(CheckoutAttempt)) == 0


def test_uncertain_qr_creation_waits_then_reconciles_a_late_credit(client, context, monkeypatch):
    _, item = prepare_shop(client)
    settings, engine = context
    original = draft(client, item)
    created = []

    def uncertain(_gateway, attempt_id, amount, _deadline):
        created.append((attempt_id, amount))
        raise GatewayError("Response lost")

    monkeypatch.setattr(MockGateway, "create_qr", uncertain)
    assert start_checkout(client, original).status_code == 503
    retry = start_checkout(client, original)
    assert retry.status_code == 200 and retry.json()["qr"] is None
    attempt_id, amount = created[0]
    assert len(created) == 1
    with Session(engine) as db:
        shop = db.get(Shop, SHOP)
        provider = MockGateway(shop, settings)
        endpoint = f"/api/webhooks/mock/{shop.webhook_endpoint_key}"
    body = json.dumps({
        "account_id": provider.account_id, "event": "qr_code.credited",
        "payload": {
            "qr_code": {"entity": {
                "id": f"mock_qr_{attempt_id}", "notes": {"skipq_checkout": attempt_id},
                "type": "upi_qr", "usage": "single_use", "fixed_amount": True,
                "payment_amount": amount,
            }},
            "payment": {"entity": {
                "id": f"mock_pay_{attempt_id}", "amount": amount,
                "currency": "INR", "method": "upi", "status": "captured", "captured": True,
            }},
        },
    }).encode()
    signed = (endpoint, body, signature(provider.secret, body))
    assert send_credit(client, signed, "recover").status_code == 503
    with engine.begin() as db:
        db.execute(sa.update(CheckoutAttempt).where(CheckoutAttempt.id == attempt_id).values(
            created_at=utc_now() - timedelta(minutes=6), expires_at=utc_now() - timedelta(minutes=1),
        ))
    assert send_credit(client, signed, "recover").json()["outcome"] == "LATE_CREDIT"
    with Session(engine) as db:
        assert run_once(db, settings) == {"expired": 0, "closed": 1, "refunds_updated": 1}


def test_razorpay_wire_contract_without_network(monkeypatch):
    calls = []
    expiry = utc_now().replace(microsecond=0) + timedelta(minutes=5)
    request = httpx.Request("GET", "https://api.razorpay.com")
    provider = RazorpayGateway(GatewaySettings(
        account_id="acc_Example", key_id="example-key", key_secret="example-secret", webhook_secret="test",
    ))

    def transport(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/downtimes"):
            data = {"items": []}
        elif method == "POST" and url.endswith("/qr_codes"):
            data = {
                "id": "qr_test", "image_url": "https://rzp.io/demo", "payment_amount": 100,
                "close_by": int(expiry.timestamp()), "fixed_amount": True, "usage": "single_use",
            }
        elif url.endswith("/close"):
            data = {"status": "closed"}
        elif url.endswith("/qr_test"):
            data = {"id": "qr_test", "payments_count_received": 1, "status": "active"}
        else:
            data = {"id": "rfnd_test", "payment_id": "pay_test", "amount": 100, "status": "processed"}
        return httpx.Response(200, request=request, json=data)

    monkeypatch.setattr(httpx, "request", transport)
    assert provider.upi_available()
    assert provider.create_qr("internal", 100, expiry).expires_at == expiry
    body = calls[1][2]["json"]
    assert {key: body[key] for key in ("type", "usage", "fixed_amount", "payment_amount")} == {
        "type": "upi_qr", "usage": "single_use", "fixed_amount": True, "payment_amount": 100,
    }
    assert provider.credited("qr_test")
    provider.close_qr("qr_test")
    assert provider.refund("pay_test", 100, "stable-refund-id", None).status == "processed"
    assert calls[-1][2]["headers"] == {"X-Refund-Idempotency": "stable-refund-id"}
