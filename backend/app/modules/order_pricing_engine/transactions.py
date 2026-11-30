import hashlib
import json

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Shop
from app.modules.auth_rbac.security import Principal

from .models import CommerceEvent, CommerceOperation


def lock_shop(db: Session, shop_id: str, *, active_only: bool = True) -> Shop:
    """Serialize commerce writes and event positions per tenant."""
    update = sa.update(Shop).where(Shop.id == shop_id)
    if active_only:
        update = update.where(Shop.active)
    shop = db.scalar(update.values(catalog_revision=Shop.catalog_revision).returning(Shop)
                     .execution_options(populate_existing=True))
    if shop is None:
        raise HTTPException(404, "Shop not found")
    return shop


def event(
    db: Session, shop: Shop, event_type: str, data: dict, *, order_id: str | None = None
) -> None:
    shop.event_position += 1
    db.add(CommerceEvent(
        shop_id=shop.id, position=shop.event_position, event_type=event_type,
        order_id=order_id, data=data,
    ))


def operation(
    db: Session, principal: Principal, action: str, key: str | None, request_data: dict,
) -> tuple[CommerceOperation, bool]:
    if not key or len(key) > 128 or any(not 33 <= ord(char) <= 126 for char in key):
        raise HTTPException(422, "A valid Idempotency-Key header is required")
    digest = hashlib.sha256(json.dumps(
        request_data, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    pk = (principal.shop_id, action, principal.user_id or principal.session_id, key)
    current = db.get(CommerceOperation, pk)
    if current is not None:
        if current.fingerprint != digest:
            raise HTTPException(409, "Idempotency key is already bound to a different request")
        return current, False
    current = CommerceOperation(
        shop_id=pk[0], action=pk[1], actor=pk[2], key=pk[3], fingerprint=digest,
    )
    db.add(current)
    return current, True
