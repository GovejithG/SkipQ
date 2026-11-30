import hashlib
import hmac
import json
import re

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request

from app.db import utc_now
from app.models import CheckoutAttempt, Order, PaymentWebhookEvent, Shop
from app.modules.auth_rbac.dependencies import Database, require_browser_proof
from app.modules.auth_rbac.pos import Staff
from app.modules.order_pricing_engine.transactions import lock_shop

from .providers import GatewayError, gateway_for, signature
from .settlement import apply_paid, expire_order, payment_attempt, queue_refund, record_payment

router = APIRouter(tags=["payment webhooks"])


async def read_webhook(request: Request) -> bytes:
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > 64 * 1024:
            raise HTTPException(413, "Webhook body is too large")
        body.extend(part)
    return bytes(body)


def _credit(data: dict, provider: str) -> tuple[str, str, int, str | None]:
    try:
        qr = data["payload"]["qr_code"]["entity"]
        payment = data["payload"]["payment"]["entity"]
        qr_id, payment_id, amount = qr["id"], payment["id"], payment["amount"]
        qr_pattern = r"mock_qr_[a-f0-9]{32}" if provider == "mock" else r"qr_[a-zA-Z0-9]{1,90}"
        payment_pattern = r"mock_pay_[a-f0-9]{32}" if provider == "mock" else r"pay_[a-zA-Z0-9]{1,90}"
        if not (
            re.fullmatch(qr_pattern, qr_id)
            and re.fullmatch(payment_pattern, payment_id)
            and type(amount) is int and 0 < amount <= 2_147_483_647
            and payment.get("currency") == "INR" and payment.get("method") == "upi"
            and payment.get("status") == "captured" and payment.get("captured") is True
        ):
            raise ValueError
        notes = qr.get("notes")
        reference = notes.get("skipq_checkout") if isinstance(notes, dict) else None
        return qr_id, payment_id, amount, reference
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise HTTPException(422, "Invalid credited QR payload") from error


def process_webhook(
    db: Database, request: Request, provider: str, endpoint_key: str, body: bytes,
    event_id: str, supplied_signature: str,
) -> dict:
    settings = request.app.state.settings
    if provider not in {"mock", "razorpay"} or provider != settings.payment_provider:
        raise HTTPException(404, "Webhook not found")
    shop = db.scalar(sa.select(Shop).where(
        Shop.webhook_endpoint_key == endpoint_key,
    ))
    if shop is None:
        raise HTTPException(404, "Webhook not found")
    try:
        provider_client = gateway_for(shop, settings)
    except GatewayError as error:
        raise HTTPException(503, "Webhook configuration unavailable") from error
    if not (
        re.fullmatch(r"[a-f0-9]{64}", supplied_signature)
        and hmac.compare_digest(signature(provider_client.secret, body), supplied_signature)
    ):
        raise HTTPException(401, "Invalid webhook credentials")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", event_id):
        raise HTTPException(422, "Missing or invalid webhook event ID")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise HTTPException(422, "Invalid webhook body") from error
    if not isinstance(data, dict) or data.get("account_id") != provider_client.account_id:
        raise HTTPException(401, "Invalid webhook account")
    event_type = data.get("event")
    if not isinstance(event_type, str) or not 1 <= len(event_type) <= 100:
        raise HTTPException(422, "Invalid webhook type")

    shop = lock_shop(db, shop.id, active_only=False)
    account = provider_client.account_id
    prior = db.scalar(sa.select(PaymentWebhookEvent).where(
        PaymentWebhookEvent.shop_id == shop.id, PaymentWebhookEvent.provider == provider,
        PaymentWebhookEvent.provider_account_id == account,
        PaymentWebhookEvent.provider_event_id == event_id,
    ))
    body_digest = hashlib.sha256(body).hexdigest()
    if prior:
        if prior.body_digest != body_digest:
            raise HTTPException(409, "Webhook event ID is already in use")
        return {"outcome": prior.outcome}
    delivery = PaymentWebhookEvent(
        shop_id=shop.id, provider=provider, provider_account_id=account,
        provider_event_id=event_id, event_type=event_type, body_digest=body_digest, outcome="IGNORED",
    )
    db.add(delivery)
    if event_type == "qr_code.credited":
        qr_id, payment_id, amount, reference = _credit(data, provider)
        delivery.qr_id, delivery.provider_payment_id = qr_id, payment_id
        attempt = db.scalar(sa.select(CheckoutAttempt).where(
            CheckoutAttempt.shop_id == shop.id, CheckoutAttempt.provider == provider,
            CheckoutAttempt.provider_account_id == account, CheckoutAttempt.qr_id == qr_id,
        ))
        if attempt is None and isinstance(reference, str) and len(reference) <= 32:
            attempt = db.scalar(sa.select(CheckoutAttempt).where(
                CheckoutAttempt.id == reference, CheckoutAttempt.shop_id == shop.id,
                CheckoutAttempt.provider == provider, CheckoutAttempt.provider_account_id == account,
                CheckoutAttempt.qr_id.like("pending_%"),
            ))
            if attempt is not None:
                _recover_expired_qr(db, shop, attempt, qr_id, data["payload"]["qr_code"]["entity"])
        if attempt is not None:
            delivery.outcome = _apply_credit(db, shop, attempt, payment_id, amount)
    delivery.processed_at = utc_now()
    db.commit()
    return {"outcome": delivery.outcome}


def _recover_expired_qr(
    db: Database, shop: Shop, attempt: CheckoutAttempt, qr_id: str, entity: dict,
) -> None:
    """Use signed QR metadata to reconcile an uncertain creation after expiry."""
    order = db.scalar(sa.select(Order).where(Order.id == attempt.order_id, Order.shop_id == shop.id))
    if order.status != "VOIDED" and utc_now() < attempt.expires_at:
        raise HTTPException(503, "QR is still being registered")
    if not (
        entity.get("type") == "upi_qr" and entity.get("usage") == "single_use"
        and entity.get("fixed_amount") is True and entity.get("payment_amount") == attempt.amount_paise
    ):
        raise HTTPException(422, "QR did not match the checkout reservation")
    attempt.qr_id = qr_id
    attempt.close_requested = True


def _apply_credit(db: Database, shop: Shop, attempt: CheckoutAttempt, payment_id: str, amount: int) -> str:
    order = db.scalar(sa.select(Order).where(Order.id == attempt.order_id, Order.shop_id == shop.id))
    expire_order(db, shop, order, attempt)
    matches = (
        order.payment_method == "UPI" and amount == attempt.amount_paise == order.total_paise
        and attempt.quote_revision == order.quote_revision and attempt.currency == order.currency == "INR"
    )
    if order.status == "AWAITING_PAYMENT" and matches:
        outcome = "SETTLED"
    elif order.status == "VOIDED":
        outcome = "LATE_CREDIT"
    elif not matches:
        outcome = "AMOUNT_MISMATCH"
    else:
        outcome = "EXTRA_CREDIT"
    record = record_payment(
        db, order, attempt.provider, attempt.provider_account_id, payment_id, amount, outcome,
    )
    if record is None:
        return "DUPLICATE_PAYMENT"
    if outcome == "SETTLED":
        apply_paid(db, shop, order)
    else:
        queue_refund(db, shop.id, record, outcome)
    return outcome


@router.post("/api/webhooks/{provider}/{endpoint_key}")
def receive(
    provider: str, endpoint_key: str, request: Request, db: Database,
    body: bytes = Depends(read_webhook),
):
    return process_webhook(
        db, request, provider, endpoint_key, body,
        request.headers.get("x-razorpay-event-id", ""),
        request.headers.get("x-razorpay-signature", ""),
    )


@router.post("/api/pos/demo/orders/{order_id}/simulate-credit",
             dependencies=[Depends(require_browser_proof)])
def simulate_credit(order_id: str, request: Request, principal: Staff, db: Database):
    principal.require("mock.credit")
    if request.app.state.settings.payment_provider != "mock":
        raise HTTPException(404, "Demo payment unavailable")
    order = db.scalar(sa.select(Order).where(Order.id == order_id, Order.shop_id == principal.shop_id))
    if order is None:
        raise HTTPException(404, "Order not found")
    attempt = payment_attempt(db, order)
    if not attempt or not attempt.display_url or attempt.provider != "mock":
        raise HTTPException(409, "No mock QR is available for this order")
    shop = db.get(Shop, principal.shop_id)
    provider = gateway_for(shop, request.app.state.settings)
    body = json.dumps({
        "account_id": provider.account_id, "event": "qr_code.credited",
        "payload": {
            "qr_code": {"entity": {"id": attempt.qr_id}},
            "payment": {"entity": {
                "id": f"mock_pay_{attempt.id}", "amount": attempt.amount_paise,
                "currency": "INR", "method": "upi", "status": "captured", "captured": True,
            }},
        },
    }, separators=(",", ":")).encode()
    return process_webhook(
        db, request, "mock", shop.webhook_endpoint_key, body,
        f"mock_event_{attempt.id}", signature(provider.secret, body),
    )
