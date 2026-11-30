from secrets import token_urlsafe
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request, Response

from app.db import utc_now
from app.models import DeviceSession, Shop

from .dependencies import (
    Database, customer_by_cookie, customer_principal, require_browser_proof,
)
from .schemas import CustomerEntry
from .security import (
    CUSTOMER_COOKIE, KIOSK_TTL, ORDER_PATH, Principal, audit, clear_cookie, digest,
    invalid_credentials, qr_is_valid, rate_limit, set_cookie,
)

router = APIRouter(prefix="/api/order/session", tags=["customer session"])
browser = [Depends(require_browser_proof)]
Customer = Annotated[Principal, Depends(customer_principal)]


@router.post("", dependencies=browser)
def open_session(body: CustomerEntry, request: Request, response: Response, db: Database):
    rate_limit(db, request, "customer-entry", 30)
    if not qr_is_valid(request.app.state.settings, body.shop_id, body.exp, body.sig):
        raise invalid_credentials()
    shop = db.scalar(sa.select(Shop.id).where(Shop.id == body.shop_id, Shop.active))
    if shop is None:
        raise invalid_credentials()

    credential = request.cookies.get(CUSTOMER_COOKIE)
    existing = customer_by_cookie(db, credential, shop_id=shop)
    if existing is None:
        credential = token_urlsafe(32)
        session = DeviceSession(
            shop_id=shop, kind="CUSTOMER", credential_digest=digest(credential),
            expires_at=utc_now() + KIOSK_TTL,
        )
        db.add(session)
        db.flush()
        audit(db, request, shop, "CUSTOMER_SESSION_OPENED", "session", session.id,
              session_id=session.id)
    db.commit()
    set_cookie(response, CUSTOMER_COOKIE, credential, KIOSK_TTL, ORDER_PATH)
    return _response(shop)


def _response(shop_id: str) -> dict:
    return {"shop_id": shop_id, "role": "CUSTOMER", "idle_timeout_seconds": 120}


@router.get("")
def current_session(principal: Customer):
    principal.require("customer.session")
    return _response(principal.shop_id)


@router.delete("", status_code=204, dependencies=browser)
def end_session(request: Request, response: Response, principal: Customer, db: Database):
    principal.require("customer.session")
    db.execute(sa.update(DeviceSession).where(
        DeviceSession.id == principal.session_id, DeviceSession.shop_id == principal.shop_id,
        DeviceSession.kind == "CUSTOMER",
    ).values(revoked_at=utc_now()))
    db.commit()
    clear_cookie(response, CUSTOMER_COOKIE, ORDER_PATH)
