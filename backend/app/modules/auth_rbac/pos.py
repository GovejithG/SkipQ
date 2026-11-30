from secrets import token_urlsafe
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request, Response

from app.db import utc_now
from app.models import DeviceSession, Shop, User

from .dependencies import (
    Database, bound_device_predicate, require_browser_proof, staff_principal,
)
from .models import LoginSession
from .schemas import PairDevice, StaffLogin
from .security import (
    DEVICE_COOKIE, DEVICE_TTL, DUMMY_HASH, PASSWORD_HASH, PIN_LOCK_TTL, POS_PATH,
    STAFF_COOKIE, STAFF_TTL, Principal, Role, audit, clear_cookie, digest,
    invalid_credentials, issue_jwt, rate_limit, set_cookie,
)

router = APIRouter(prefix="/api/pos/auth", tags=["staff auth"])
browser = [Depends(require_browser_proof)]
Staff = Annotated[Principal, Depends(staff_principal)]


@router.post("/pair", dependencies=browser)
def pair(body: PairDevice, request: Request, response: Response, db: Database):
    rate_limit(db, request, "staff-pair", 12)
    credential = token_urlsafe(32)
    now = utc_now()
    statement = sa.update(DeviceSession).where(
        DeviceSession.kind == "STAFF",
        DeviceSession.credential_digest == f"pair:{digest(body.enrollment_code)}",
        DeviceSession.revoked_at.is_(None), DeviceSession.expires_at > now,
        sa.exists().where(Shop.id == DeviceSession.shop_id, Shop.active),
    )
    if body.shop_id is not None:
        statement = statement.where(DeviceSession.shop_id == body.shop_id)
    device = db.execute(statement.values(credential_digest=digest(credential), expires_at=now + DEVICE_TTL)
                        .returning(DeviceSession.id, DeviceSession.shop_id)).one_or_none()
    if device is None:
        raise invalid_credentials()
    audit(db, request, device.shop_id, "DEVICE_PAIRED", "device", device.id, session_id=device.id)
    db.commit()
    set_cookie(response, DEVICE_COOKIE, credential, DEVICE_TTL, POS_PATH)
    clear_cookie(response, STAFF_COOKIE, POS_PATH)
    return {"shop_id": device.shop_id, "device_id": device.id}


@router.get("/device")
def paired_device(request: Request, db: Database):
    shop = db.execute(sa.select(Shop.id, Shop.name).join(
        DeviceSession, DeviceSession.shop_id == Shop.id,
    ).where(Shop.active, *bound_device_predicate(None, request.cookies.get(DEVICE_COOKIE)))).one_or_none()
    if shop is None:
        raise invalid_credentials()
    return {"shop_id": shop.id, "shop_name": shop.name}


@router.post("/login", dependencies=browser)
def login(body: StaffLogin, request: Request, response: Response, db: Database):
    rate_limit(db, request, "staff-login", 20)
    predicates = bound_device_predicate(body.shop_id, request.cookies.get(DEVICE_COOKIE))
    # Lock the device row while reading and updating consecutive failures.
    device = db.scalar(sa.update(DeviceSession).where(
        *predicates, sa.exists().where(Shop.id == DeviceSession.shop_id, Shop.active),
    ).values(failed_attempts=DeviceSession.failed_attempts).returning(DeviceSession))
    if device is None:
        raise invalid_credentials()
    now = utc_now()
    if device.locked_until is not None and device.locked_until > now:
        raise invalid_credentials()
    if device.locked_until is not None:
        device.failed_attempts = 0
        device.locked_until = None

    user = db.scalar(sa.select(User).where(
        User.id == body.staff_id, User.shop_id == device.shop_id, User.enabled,
        User.role.in_((Role.CASHIER, Role.KITCHEN)),
    ))
    valid = PASSWORD_HASH.verify(body.pin, user.pin_hash if user else DUMMY_HASH)
    if not (valid and user):
        device.failed_attempts += 1
        if device.failed_attempts >= 5:
            device.locked_until = now + PIN_LOCK_TTL
        audit(db, request, device.shop_id, "STAFF_LOGIN_DENIED", "device", device.id,
              session_id=device.id)
        db.commit()
        raise invalid_credentials()

    device.failed_attempts = 0
    db.execute(sa.update(LoginSession).where(
        LoginSession.shop_id == device.shop_id, LoginSession.device_id == device.id,
        LoginSession.revoked_at.is_(None),
    ).values(revoked_at=now))
    until = min(now + STAFF_TTL, device.expires_at)
    login_session = LoginSession(
        shop_id=device.shop_id, user_id=user.id, device_id=device.id, expires_at=until
    )
    db.add(login_session)
    db.flush()
    cookie = issue_jwt(
        request.app.state.settings,
        {"sid": login_session.id, "sub": user.id, "shop_id": user.shop_id},
        "staff", until,
    )
    set_cookie(response, STAFF_COOKIE, cookie, until - now, POS_PATH)
    audit(db, request, device.shop_id, "STAFF_LOGIN", "user", user.id,
          actor_user_id=user.id, session_id=device.id)
    result = {"shop_id": user.shop_id, "user_id": user.id, "role": user.role}
    db.commit()
    return result


@router.get("/session")
def session(principal: Staff):
    principal.require("pos.session")
    return {"shop_id": principal.shop_id, "user_id": principal.user_id, "role": principal.role}


@router.post("/logout", status_code=204, dependencies=browser)
def logout(request: Request, response: Response, principal: Staff, db: Database):
    principal.require("pos.session")
    db.execute(sa.update(LoginSession).where(
        LoginSession.id == principal.session_id, LoginSession.shop_id == principal.shop_id,
        LoginSession.revoked_at.is_(None),
    ).values(revoked_at=utc_now()))
    audit(db, request, principal.shop_id, "STAFF_LOGOUT", "user", principal.user_id,
          actor_user_id=principal.user_id)
    db.commit()
    clear_cookie(response, STAFF_COOKIE, POS_PATH)
