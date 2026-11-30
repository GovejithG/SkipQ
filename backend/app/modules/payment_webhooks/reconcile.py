"""Process expired QR closures and durable refund work."""

import argparse
import logging
import time

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import make_engine, utc_now
from app.models import CheckoutAttempt, Order, Shop
from app.modules.order_pricing_engine.models import PaymentRecord, RefundJob
from app.modules.order_pricing_engine.transactions import lock_shop

from .providers import GatewayError, gateway_for
from .settlement import expire_order

logger = logging.getLogger(__name__)
BATCH_SIZE = 50


def expire_pending(db: Session, provider: str) -> int:
    rows = db.execute(sa.select(CheckoutAttempt.id, CheckoutAttempt.shop_id)
        .join(Order, (Order.id == CheckoutAttempt.order_id) & (Order.shop_id == CheckoutAttempt.shop_id))
        .where(
            CheckoutAttempt.provider == provider, CheckoutAttempt.expires_at <= utc_now(),
            Order.status == "AWAITING_PAYMENT", Order.payment_method == "UPI",
        ).order_by(CheckoutAttempt.expires_at).limit(BATCH_SIZE)).all()
    db.commit()
    expired = 0
    for attempt_id, shop_id in rows:
        shop = lock_shop(db, shop_id, active_only=False)
        attempt = db.get(CheckoutAttempt, attempt_id)
        if attempt:
            order = db.scalar(sa.select(Order).where(
                Order.shop_id == shop.id, Order.id == attempt.order_id,
            ))
            expired += int(expire_order(db, shop, order, attempt))
        db.commit()
        db.expire_all()
    return expired


def close_pending(db: Session, settings: Settings) -> int:
    rows = db.execute(sa.select(CheckoutAttempt.id, CheckoutAttempt.shop_id)
        .where(
            CheckoutAttempt.close_requested, CheckoutAttempt.provider == settings.payment_provider,
        ).order_by(CheckoutAttempt.expires_at).limit(BATCH_SIZE)).all()
    db.commit()
    closed = 0
    for attempt_id, shop_id in rows:
        attempt = db.get(CheckoutAttempt, attempt_id)
        if not attempt or not attempt.close_requested:
            db.rollback()
            continue
        try:
            gateway = gateway_for(db.get(Shop, shop_id), settings)
            qr_id, account_id = attempt.qr_id, attempt.provider_account_id
            db.commit()
            if gateway.account_id != account_id:
                raise GatewayError("Provider account changed")
            gateway.close_qr(qr_id)
        except (GatewayError, HTTPException):
            db.rollback()
            logger.warning("QR closure remains pending for shop %s", shop_id)
            continue
        db.execute(sa.update(CheckoutAttempt).where(
            CheckoutAttempt.id == attempt_id, CheckoutAttempt.shop_id == shop_id,
        ).values(close_requested=False))
        db.commit()
        closed += 1
    return closed


def process_refunds(db: Session, settings: Settings) -> int:
    rows = db.execute(sa.select(RefundJob.id, RefundJob.shop_id)
        .join(PaymentRecord, (PaymentRecord.id == RefundJob.payment_record_id)
              & (PaymentRecord.shop_id == RefundJob.shop_id))
        .where(
            RefundJob.status.in_(("PENDING", "SUBMITTED")),
            PaymentRecord.provider == settings.payment_provider,
        ).order_by(RefundJob.updated_at, RefundJob.id).limit(BATCH_SIZE)).all()
    db.commit()
    processed = 0
    for job_id, shop_id in rows:
        job = db.get(RefundJob, job_id)
        if not job or job.status not in {"PENDING", "SUBMITTED"}:
            db.rollback()
            continue
        payment = db.scalar(sa.select(PaymentRecord).where(
            PaymentRecord.id == job.payment_record_id, PaymentRecord.shop_id == shop_id,
        ))
        try:
            provider = gateway_for(db.get(Shop, shop_id), settings)
            payment_id, amount, account = payment.payment_id, payment.amount_paise, payment.provider_account_id
            refund_id = job.provider_refund_id
            db.commit()
            if provider.account_id != account:
                raise GatewayError("Provider account changed")
            refund = provider.refund(payment_id, amount, job_id, refund_id)
        except (GatewayError, HTTPException):
            db.rollback()
            logger.warning("Refund remains pending for shop %s", shop_id)
            db.execute(sa.update(RefundJob).where(
                RefundJob.id == job_id, RefundJob.shop_id == shop_id,
                RefundJob.status.in_(("PENDING", "SUBMITTED")),
            ).values(updated_at=utc_now()))
            db.commit()
            continue
        new_status = {"pending": "SUBMITTED", "processed": "COMPLETED", "failed": "FAILED"}[refund.status]
        db.execute(sa.update(RefundJob).where(
            RefundJob.id == job_id, RefundJob.shop_id == shop_id,
            RefundJob.status.in_(("PENDING", "SUBMITTED")),
        ).values(
            provider_refund_id=refund.id, status=new_status, updated_at=utc_now(),
        ))
        db.commit()
        processed += 1
    return processed


def run_once(db: Session, settings: Settings) -> dict[str, int]:
    return {
        "expired": expire_pending(db, settings.payment_provider),
        "closed": close_pending(db, settings),
        "refunds_updated": process_refunds(db, settings),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=int, default=0, help="Run every N seconds. Default runs once.")
    args = parser.parse_args()
    if args.interval < 0:
        parser.error("--interval must be nonnegative")
    logging.basicConfig(level=logging.INFO)
    settings = Settings()
    engine = make_engine(settings.database_url)
    try:
        while True:
            with Session(engine, expire_on_commit=False) as db:
                logger.info("Payment reconciliation: %s", run_once(db, settings))
            if not args.interval:
                return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
