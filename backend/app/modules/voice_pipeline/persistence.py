import json
import logging
from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.db import utc_now
from app.models import DeviceSession, Order
from app.modules.auth_rbac.security import Principal
from app.modules.ledger_reconciliation.tokens import token_business_date
from app.modules.order_pricing_engine.transactions import lock_shop

from .catalog import load_menu, validate_items
from .models import VoiceAttempt, VoiceDailyUsage, VoiceOrderTelemetry
from .schemas import Extraction, VoiceError

logger = logging.getLogger("skipq.voice_order")


def configure_voice_logging() -> None:
    logger.setLevel(logging.INFO)
    if not logger.hasHandlers():
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)


def timeout_error() -> VoiceError:
    return VoiceError(504, "VOICE_TIMEOUT", "Voice took too long. You can tap to order.")


def response_data(attempt_id: str, result: Extraction) -> dict:
    return {
        **result.model_dump(), "voice_request_id": attempt_id,
        "clarification_required": not result.items,
        "low_confidence": bool(result.items) and result.confidence_score < 0.75,
    }


def admit(db: Session, principal: Principal, key: str, cap: int) -> tuple[str, Extraction | None]:
    lock_shop(db, principal.shop_id)
    previous = db.scalar(sa.select(VoiceAttempt).where(
        VoiceAttempt.shop_id == principal.shop_id, VoiceAttempt.session_id == principal.session_id,
        VoiceAttempt.request_key == key,
    ))
    if previous is not None:
        if previous.state == "DONE" and previous.result is not None:
            result = Extraction.model_validate(previous.result)
            validate_items(result, load_menu(db, principal.shop_id))
            db.commit()
            return previous.id, result
        if previous.state == "RUNNING":
            if utc_now() - previous.created_at <= timedelta(seconds=5):
                raise VoiceError(409, "VOICE_PENDING", "That voice request is still processing.")
            previous.state, previous.error_code = "FAILED", "VOICE_TIMEOUT"
            db.commit()
            raise timeout_error()
        if previous.error_code == "VOICE_TIMEOUT":
            raise timeout_error()
        code = previous.error_code or "VOICE_UNAVAILABLE"
        raise VoiceError(503 if code == "VOICE_UNAVAILABLE" else 422, code, "Please tap to order or try voice again.")

    when = token_business_date(utc_now())
    quota = db.get(VoiceDailyUsage, (principal.shop_id, when))
    used = quota.requests if quota else 0
    if used >= cap:
        raise VoiceError(429, "VOICE_DAILY_CAP_REACHED", "Voice is unavailable for this shop today. You can tap to order.")
    if quota is None:
        db.add(VoiceDailyUsage(shop_id=principal.shop_id, business_date=when, requests=1))
    else:
        quota.requests += 1
    attempt = VoiceAttempt(shop_id=principal.shop_id, session_id=principal.session_id, request_key=key)
    db.add(attempt)
    db.flush()
    attempt_id = attempt.id
    db.commit()
    return attempt_id, None


def complete_attempt(
    db: Session, principal: Principal, attempt_id: str, result: Extraction, asr_ms: int, llm_ms: int | None,
) -> None:
    lock_shop(db, principal.shop_id)
    validate_items(result, load_menu(db, principal.shop_id))
    attempt = db.scalar(sa.update(VoiceAttempt).where(
        VoiceAttempt.id == attempt_id, VoiceAttempt.shop_id == principal.shop_id,
        VoiceAttempt.session_id == principal.session_id, VoiceAttempt.state == "RUNNING",
    ).values(state="DONE", result=result.model_dump(), asr_ms=asr_ms, llm_ms=llm_ms)
     .returning(VoiceAttempt.id))
    if attempt is None:
        db.rollback()
        raise timeout_error()
    db.commit()


def fail_attempt(
    db: Session, attempt_id: str, error_code: str, asr_ms: int | None, llm_ms: int | None,
) -> None:
    db.rollback()
    db.execute(sa.update(VoiceAttempt).where(
        VoiceAttempt.id == attempt_id, VoiceAttempt.state == "RUNNING",
    ).values(state="FAILED", error_code=error_code, asr_ms=asr_ms, llm_ms=llm_ms))
    db.commit()


def claim_reply(
    db: Session, principal: Principal, attempt_id: str, order_id: str | None,
) -> tuple[str, bool]:
    lock_shop(db, principal.shop_id)
    attempt = db.scalar(sa.select(VoiceAttempt).where(
        VoiceAttempt.id == attempt_id, VoiceAttempt.shop_id == principal.shop_id,
        VoiceAttempt.session_id == principal.session_id, VoiceAttempt.state == "DONE",
    ))
    if attempt is None or (order_id is not None and attempt.order_id != order_id):
        raise VoiceError(404, "NOT_FOUND", "Voice request not found.")
    result = Extraction.model_validate(attempt.result)
    already_final = attempt.order_id is not None and db.get(
        VoiceOrderTelemetry, (attempt.shop_id, attempt.order_id),
    ) is not None
    should_speak = bool(result.items) and not attempt.tts_claimed and not already_final
    if should_speak:
        attempt.tts_claimed = True
    db.commit()
    return result.detected_language, should_speak


def finish_reply(db: Session, attempt_id: str, elapsed: int) -> None:
    db.execute(sa.update(VoiceAttempt).where(VoiceAttempt.id == attempt_id).values(tts_ms=elapsed))
    db.commit()


def _fingerprint(items) -> list[tuple]:
    return sorted((item.item_id, item.quantity, tuple(sorted(item.modifiers))) for item in items)


def attach_voice(
    db: Session, order: Order, attempt_id: str | None, customer_items,
) -> None:
    query = sa.select(VoiceAttempt).where(
        VoiceAttempt.shop_id == order.shop_id, VoiceAttempt.session_id == order.customer_session_id,
        VoiceAttempt.state == "DONE",
    )
    if attempt_id is None:
        attempt = db.scalar(query.where(VoiceAttempt.order_id == order.id).order_by(
            VoiceAttempt.created_at.desc(), VoiceAttempt.id.desc(),
        ).limit(1))
        if attempt is None:
            return
    else:
        attempt = db.scalar(query.where(VoiceAttempt.id == attempt_id))
        if attempt is None or (attempt.order_id is not None and attempt.order_id != order.id):
            raise VoiceError(404, "NOT_FOUND", "Voice request not found.")
    extraction = Extraction.model_validate(attempt.result)
    if not extraction.items:
        raise VoiceError(409, "VOICE_CLARIFICATION_REQUIRED", "Select items from the menu first.")
    attempt.order_id = order.id
    if _fingerprint(extraction.items) != _fingerprint(customer_items):
        attempt.was_manually_edited = True


def finalize_voice_order(db: Session, order: Order) -> None:
    if db.get(VoiceOrderTelemetry, (order.shop_id, order.id)) is not None:
        return
    attempts = list(db.scalars(sa.select(VoiceAttempt).where(
        VoiceAttempt.shop_id == order.shop_id, VoiceAttempt.order_id == order.id,
        VoiceAttempt.state == "DONE",
    ).order_by(VoiceAttempt.created_at, VoiceAttempt.id)))
    if not attempts:
        return
    results = [Extraction.model_validate(attempt.result) for attempt in attempts]
    data = {
        "shop_id": order.shop_id,
        "detected_language": next(
            (value.detected_language for value in reversed(results) if value.detected_language != "unknown"),
            None,
        ),
        "avg_confidence": round(sum(result.confidence_score for result in results) / len(results), 4),
        "was_manually_edited": any(attempt.was_manually_edited for attempt in attempts),
    }
    for name in ("asr_ms", "llm_ms", "tts_ms"):
        values = [getattr(attempt, name) for attempt in attempts]
        present = [value for value in values if value is not None]
        data[name] = sum(present) if present else None
    db.add(VoiceOrderTelemetry(shop_id=order.shop_id, order_id=order.id, metrics=data))
    db.info.setdefault("voice_logs", []).append(data)


@sa.event.listens_for(Session, "after_commit")
def log_committed_voice_orders(db: Session) -> None:
    if not db.in_nested_transaction():
        for data in db.info.pop("voice_logs", ()):
            logger.info("%s", json.dumps(data, separators=(",", ":"), ensure_ascii=False))


@sa.event.listens_for(Session, "after_rollback")
def drop_aborted_logs(db: Session) -> None:
    if not db.in_nested_transaction():
        db.info.pop("voice_logs", None)


def reap_abandoned(db: Session) -> None:
    now = utc_now()
    session_expired = sa.or_(DeviceSession.expires_at <= now, DeviceSession.revoked_at.is_not(None))
    candidates = db.execute(sa.select(Order.id, Order.shop_id)
        .join(DeviceSession, (DeviceSession.shop_id == Order.shop_id) & (DeviceSession.id == Order.customer_session_id))
        .where(
            Order.status == "DRAFT", session_expired,
            sa.exists().where(VoiceAttempt.shop_id == Order.shop_id, VoiceAttempt.order_id == Order.id),
            ~sa.exists().where(VoiceOrderTelemetry.shop_id == Order.shop_id, VoiceOrderTelemetry.order_id == Order.id),
        ).order_by(Order.created_at).limit(50)).all()
    db.commit()
    for order_id, shop_id in candidates:
        lock_shop(db, shop_id, active_only=False)
        order = db.scalar(sa.select(Order).join(
            DeviceSession, (DeviceSession.shop_id == Order.shop_id) & (DeviceSession.id == Order.customer_session_id),
        ).where(Order.shop_id == shop_id, Order.id == order_id, Order.status == "DRAFT", session_expired))
        if order is not None:
            finalize_voice_order(db, order)
        db.commit()
