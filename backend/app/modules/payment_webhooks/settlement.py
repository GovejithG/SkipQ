import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db import utc_now
from app.models import CheckoutAttempt, Order, Shop
from app.modules.ledger_reconciliation.tokens import next_daily_token
from app.modules.order_pricing_engine.models import PaymentRecord, RefundJob
from app.modules.order_pricing_engine.transactions import event
from app.modules.voice_pipeline.persistence import finalize_voice_order


def order_data(order: Order) -> dict:
    return {
        "order_id": order.id, "shop_id": order.shop_id, "status": order.status,
        "version": order.version, "catalog_revision": order.quote_revision,
        "subtotal_paise": order.subtotal_paise, "parcel_paise": order.parcel_paise,
        "tax_paise": order.tax_paise, "total_paise": order.total_paise,
        "currency": order.currency, "sanity_flag": order.sanity_flag,
        "payment_method": order.payment_method, "token_number": order.token_number,
        "token_date": order.token_date.isoformat() if order.token_date is not None else None,
        "void_reason": order.void_reason,
    }


def payment_attempt(db: Session, order: Order) -> CheckoutAttempt | None:
    return db.scalar(sa.select(CheckoutAttempt).where(
        CheckoutAttempt.shop_id == order.shop_id, CheckoutAttempt.order_id == order.id,
    ).order_by(CheckoutAttempt.created_at.desc(), CheckoutAttempt.id.desc()).limit(1))


def customer_status(order: Order, attempt: CheckoutAttempt | None) -> dict:
    data = order_data(order)
    data["expires_at"] = attempt.expires_at.isoformat() if attempt else None
    data["payment_verification"] = None
    data["qr"] = None
    if order.status == "AWAITING_PAYMENT" and attempt:
        data["payment_verification"] = "CREDIT_REPORTED" if attempt.provider_credited else "PENDING"
        if attempt.display_url and utc_now() < attempt.expires_at:
            data["qr"] = {
                "qr_id": attempt.qr_id, "display_url": attempt.display_url,
                "amount_paise": attempt.amount_paise, "expires_at": data["expires_at"],
                "provider": attempt.provider,
            }
    elif order.token_number is not None:
        data["payment_verification"] = "VERIFIED"
    return data


def expire_order(db: Session, shop: Shop, order: Order, attempt: CheckoutAttempt) -> bool:
    if order.status != "AWAITING_PAYMENT" or utc_now() < attempt.expires_at:
        return False
    order.status, order.void_reason = "VOIDED", "QR_EXPIRED"
    order.version += 1
    attempt.close_requested = attempt.close_requested or attempt.display_url is not None
    event(db, shop, "order.status_changed", order_data(order), order_id=order.id)
    finalize_voice_order(db, order)
    return True


def record_payment(
    db: Session, order: Order, provider: str, account_id: str, payment_id: str,
    amount: int, outcome: str,
) -> str | None:
    records = PaymentRecord.__table__
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    return db.scalar(insert(records).values(
        shop_id=order.shop_id, order_id=order.id,
        settled_order_id=order.id if outcome == "SETTLED" else None,
        provider=provider, provider_account_id=account_id, payment_id=payment_id,
        amount_paise=amount, currency="INR", outcome=outcome,
    ).on_conflict_do_nothing(
        index_elements=[records.c.provider, records.c.provider_account_id, records.c.payment_id],
    ).returning(records.c.id))


def apply_paid(db: Session, shop: Shop, order: Order) -> None:
    if order.status != "AWAITING_PAYMENT" or order.token_number is not None:
        raise RuntimeError("Payment requires an awaiting order without a token")
    now = utc_now()
    order.token_date, order.token_number = next_daily_token(db.connection(), shop.id, now)
    order.status, order.paid_at = "PAID", now
    order.version += 1
    event(db, shop, "order.paid", order_data(order), order_id=order.id)


def queue_refund(db: Session, shop_id: str, payment_record_id: str, reason: str, *, cash=False) -> None:
    db.add(RefundJob(
        shop_id=shop_id, payment_record_id=payment_record_id, reason=reason,
        status="MANUAL" if cash else "PENDING",
    ))
