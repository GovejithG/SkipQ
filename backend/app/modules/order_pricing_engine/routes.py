from datetime import timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request

from app.db import utc_now
from app.models import CheckoutAttempt, Order
from app.modules.auth_rbac.admin import Owner
from app.modules.auth_rbac.customer import Customer
from app.modules.auth_rbac.dependencies import Database, require_browser_proof, require_owned_order
from app.modules.auth_rbac.pos import Staff
from app.modules.auth_rbac.security import Principal, audit
from app.modules.payment_webhooks.providers import GatewayError, gateway_for
from app.modules.payment_webhooks.settlement import (
    apply_paid, customer_status, expire_order, order_data, payment_attempt,
    queue_refund, record_payment,
)
from app.modules.voice_pipeline.persistence import attach_voice, finalize_voice_order

from .models import CommerceOperation, PaymentRecord
from .pricing import (
    CancelCashInput, CashInput, CheckoutInput, DraftEdit, DraftInput, VoidInput,
    checkout_quote, price_order, save_quote,
)
from .transactions import event, lock_shop, operation

router = APIRouter(tags=["orders and checkout"])
browser = [Depends(require_browser_proof)]
QR_TTL = timedelta(minutes=5)
MIN_QR_TTL = timedelta(minutes=3)
POLL_INTERVAL = timedelta(seconds=5)


def _staff_order(db: Database, principal: Principal, order_id: str) -> Order:
    order = db.scalar(sa.select(Order).where(Order.id == order_id, Order.shop_id == principal.shop_id))
    if order is None:
        raise HTTPException(404, "Order not found")
    return order


def _version(order: Order, version: int) -> None:
    if order.version != version:
        raise HTTPException(409, "Order version changed")


@router.post("/api/order/orders", status_code=201, dependencies=browser)
def create_draft(body: DraftInput, principal: Customer, db: Database):
    principal.require("orders.own")
    shop = lock_shop(db, principal.shop_id)
    quote = price_order(db, shop.id, body.items)
    order = Order(shop_id=shop.id, customer_session_id=principal.session_id)
    db.add(order)
    save_quote(db, order, shop.catalog_revision, quote)
    attach_voice(db, order, body.voice_request_id, body.items)
    db.commit()
    return {**order_data(order), "items": quote.lines}


@router.patch("/api/order/orders/{order_id}", dependencies=browser)
def update_draft(order_id: str, body: DraftEdit, principal: Customer, db: Database):
    shop = lock_shop(db, principal.shop_id)
    order = require_owned_order(db, principal, order_id)
    _version(order, body.version)
    if order.status != "DRAFT":
        raise HTTPException(409, "Only a draft can be edited")
    quote = price_order(db, shop.id, body.items)
    order.version += 1
    save_quote(db, order, shop.catalog_revision, quote)
    attach_voice(db, order, body.voice_request_id, body.items)
    db.commit()
    return {**order_data(order), "items": quote.lines}


@router.post("/api/order/orders/{order_id}/checkout", dependencies=browser)
def checkout(order_id: str, body: CheckoutInput, request: Request, principal: Customer, db: Database):
    shop = lock_shop(db, principal.shop_id)
    order = require_owned_order(db, principal, order_id)
    op, fresh = operation(db, principal, "checkout", request.headers.get("idempotency-key"),
                          {"order_id": order.id, **body.model_dump()})
    if not fresh:
        if op.response and op.response.get("unavailable"):
            raise HTTPException(503, "UPI is unavailable. Choose cash or try a new checkout.")
        attempt = payment_attempt(db, order) if body.method == "UPI" else None
        if attempt and expire_order(db, shop, order, attempt):
            db.commit()
        return customer_status(order, attempt)

    _version(order, body.version)
    if order.status != "DRAFT":
        raise HTTPException(409, "Order is not a draft")
    checkout_quote(db, order, shop.catalog_revision)
    order.status, order.payment_method = "AWAITING_PAYMENT", body.method
    order.version += 1
    if body.method == "CASH":
        event(db, shop, "cash_approval.requested", order_data(order), order_id=order.id)
        op.response = customer_status(order, None)
        finalize_voice_order(db, order)
        db.commit()
        return op.response

    try:
        provider = gateway_for(shop, request.app.state.settings)
    except GatewayError as error:
        raise HTTPException(503, "UPI is unavailable. Choose cash or try again later.") from error

    now = utc_now()
    attempt = CheckoutAttempt(
        order_id=order.id, shop_id=shop.id, quote_revision=order.quote_revision,
        provider=provider.name, provider_account_id=provider.account_id,
        qr_id=f"pending_{order.id}", amount_paise=order.total_paise,
        created_at=now, expires_at=now + QR_TTL,
    )
    db.add(attempt)
    db.flush()
    attempt_id, amount, deadline = attempt.id, attempt.amount_paise, attempt.expires_at
    operation_key = (op.shop_id, op.action, op.actor, op.key)
    db.commit()

    try:
        available = provider.upi_available()
    except GatewayError:
        available = False
    if not available:
        db.expire_all()
        lock_shop(db, principal.shop_id)
        order = require_owned_order(db, principal, order_id)
        attempt = db.get(CheckoutAttempt, attempt_id)
        if order.status == "AWAITING_PAYMENT":
            order.status, order.payment_method = "DRAFT", None
            order.version += 1
            db.delete(attempt)
        db.get(CommerceOperation, operation_key).response = {"unavailable": True}
        db.commit()
        raise HTTPException(503, "UPI is unavailable. Choose cash or try a new checkout.")

    try:
        qr = provider.create_qr(attempt_id, amount, deadline)
    except GatewayError as error:
        # An uncertain create response must never cause a second QR for this order.
        raise HTTPException(503, "QR creation could not be confirmed. Check order status.") from error

    db.expire_all()
    shop = lock_shop(db, principal.shop_id)
    order = require_owned_order(db, principal, order_id)
    attempt = db.get(CheckoutAttempt, attempt_id)
    attempt.qr_id, attempt.display_url = qr.id, qr.display_url
    provider_deadline = min(attempt.expires_at, qr.expires_at)
    if provider_deadline < attempt.created_at + MIN_QR_TTL:
        attempt.expires_at = max(attempt.created_at + timedelta(microseconds=1), provider_deadline)
        attempt.close_requested = True
        if order.status == "AWAITING_PAYMENT":
            order.status, order.void_reason = "VOIDED", "QR_EXPIRED"
            order.version += 1
            event(db, shop, "order.status_changed", order_data(order), order_id=order.id)
    else:
        attempt.expires_at = provider_deadline
        expire_order(db, shop, order, attempt)
        if order.status == "VOIDED":
            attempt.close_requested = True
    finalize_voice_order(db, order)
    db.commit()
    return customer_status(order, attempt)


@router.get("/api/order/orders/{order_id}")
def status(order_id: str, request: Request, principal: Customer, db: Database, refresh_payment: bool = False):
    order = require_owned_order(db, principal, order_id)
    attempt = payment_attempt(db, order)
    if not attempt or order.status != "AWAITING_PAYMENT":
        return customer_status(order, attempt)

    if utc_now() >= attempt.expires_at or refresh_payment:
        db.expire_all()
        shop = lock_shop(db, principal.shop_id)
        order = require_owned_order(db, principal, order_id)
        attempt = payment_attempt(db, order)
        if attempt is None:
            return customer_status(order, None)
        if expire_order(db, shop, order, attempt):
            db.commit()
        elif (
            refresh_payment and order.status == "AWAITING_PAYMENT" and attempt.display_url
            and not attempt.provider_credited
            and (attempt.last_polled_at is None or utc_now() - attempt.last_polled_at >= POLL_INTERVAL)
        ):
            try:
                provider = gateway_for(shop, request.app.state.settings, attempt.provider)
            except (GatewayError, HTTPException):
                return customer_status(order, attempt)
            if provider.account_id != attempt.provider_account_id:
                return customer_status(order, attempt)
            attempt.last_polled_at = utc_now()
            db.commit()
            try:
                credited = provider.credited(attempt.qr_id)
            except GatewayError:
                credited = False
            db.expire_all()
            shop = lock_shop(db, principal.shop_id)
            order = require_owned_order(db, principal, order_id)
            attempt = payment_attempt(db, order)
            if attempt is not None:
                attempt.provider_credited = attempt.provider_credited or credited
                expire_order(db, shop, order, attempt)
                db.commit()
    return customer_status(order, attempt)


@router.post("/api/order/orders/{order_id}/cancel-cash", dependencies=browser)
def cancel_cash(order_id: str, body: CancelCashInput, request: Request, principal: Customer, db: Database):
    shop = lock_shop(db, principal.shop_id)
    order = require_owned_order(db, principal, order_id)
    op, fresh = operation(db, principal, "cancel-cash", request.headers.get("idempotency-key"),
                          {"order_id": order.id, **body.model_dump()})
    if not fresh:
        return op.response
    _version(order, body.version)
    if order.status != "AWAITING_PAYMENT" or order.payment_method != "CASH":
        raise HTTPException(409, "Only pending cash requests can be cancelled here.")
    order.status, order.void_reason = "VOIDED", "CUSTOMER_CANCELLED_CASH"
    order.version += 1
    event(db, shop, "order.status_changed", order_data(order), order_id=order.id)
    event(db, shop, "cash_approval.closed", {"outcome": "VOIDED"}, order_id=order.id)
    audit(db, request, shop.id, "ORDER_VOIDED", "order", order.id, session_id=principal.session_id,
          after={"reason": order.void_reason, "payment_method": "CASH"})
    op.response = customer_status(order, None)
    db.commit()
    return op.response


@router.post("/api/pos/orders/{order_id}/cash-approval", dependencies=browser)
def approve_cash(order_id: str, body: CashInput, request: Request, principal: Staff, db: Database):
    principal.require("orders.cash-approval")
    shop = lock_shop(db, principal.shop_id)
    order = _staff_order(db, principal, order_id)
    op, fresh = operation(db, principal, "cash-approval", request.headers.get("idempotency-key"),
                          {"order_id": order.id, **body.model_dump()})
    if not fresh:
        return op.response
    _version(order, body.version)
    if order.status != "AWAITING_PAYMENT" or order.payment_method != "CASH":
        raise HTTPException(409, "Order is not awaiting cash approval")
    if body.amount_paise <= 0 or body.amount_paise != order.total_paise:
        raise HTTPException(409, "Cash amount does not match the frozen order total")
    record = record_payment(db, order, "cash", shop.id, order.id, body.amount_paise, "SETTLED")
    if record is None:
        raise HTTPException(409, "This cash payment was already recorded")
    apply_paid(db, shop, order)
    audit(db, request, shop.id, "CASH_APPROVED", "order", order.id,
          actor_user_id=principal.user_id, after={"amount_paise": body.amount_paise})
    op.response = order_data(order)
    db.commit()
    return op.response


def _void(order_id: str, body: VoidInput, request: Request, principal: Principal, db: Database):
    principal.require("orders.void")
    shop = lock_shop(db, principal.shop_id)
    order = _staff_order(db, principal, order_id)
    op, fresh = operation(db, principal, "void", request.headers.get("idempotency-key"),
                          {"order_id": order.id, **body.model_dump()})
    if not fresh:
        return op.response
    _version(order, body.version)
    reason = body.reason.strip()
    if not reason or reason == "QR_EXPIRED":
        raise HTTPException(422, "Enter a valid reason for voiding the order")
    if order.status in {"COMPLETED", "VOIDED"}:
        raise HTTPException(409, "Order cannot be voided in its current state")
    pending_cash = order.status == "AWAITING_PAYMENT" and order.payment_method == "CASH"
    order.status, order.void_reason = "VOIDED", reason
    order.version += 1
    attempt = payment_attempt(db, order)
    if attempt and attempt.display_url and order.token_number is None:
        attempt.close_requested = True
    payment = db.scalar(sa.select(PaymentRecord).where(
        PaymentRecord.shop_id == shop.id, PaymentRecord.settled_order_id == order.id,
    ))
    if payment:
        queue_refund(db, shop.id, payment.id, "ORDER_VOIDED", cash=payment.provider == "cash")
    event(db, shop, "order.status_changed", order_data(order), order_id=order.id)
    if pending_cash:
        event(db, shop, "cash_approval.closed", {"outcome": "VOIDED"}, order_id=order.id)
    audit(db, request, shop.id, "ORDER_VOIDED", "order", order.id, actor_user_id=principal.user_id,
          after={"payment_method": order.payment_method})
    finalize_voice_order(db, order)
    op.response = order_data(order)
    db.commit()
    return op.response


@router.post("/api/pos/orders/{order_id}/void", dependencies=browser)
def cashier_void(order_id: str, body: VoidInput, request: Request, principal: Staff, db: Database):
    return _void(order_id, body, request, principal, db)


@router.post("/api/admin/orders/{order_id}/void", dependencies=browser)
def owner_void(order_id: str, body: VoidInput, request: Request, principal: Owner, db: Database):
    return _void(order_id, body, request, principal, db)
