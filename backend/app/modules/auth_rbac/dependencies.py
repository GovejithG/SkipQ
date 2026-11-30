from typing import Annotated

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from app.db import utc_now
from app.models import DeviceSession, Order, Shop, User

from .models import LoginSession
from .security import (
    CUSTOMER_COOKIE, DEVICE_COOKIE, KIOSK_TTL, ORDER_PATH, STAFF_COOKIE, Principal, Role,
    decode_jwt, digest, invalid_credentials, rate_limit, set_cookie,
)


def open_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


Database = Annotated[Session, Depends(open_db)]


def require_browser_proof(request: Request) -> None:
    if (
        request.headers.get("origin") not in request.app.state.allowed_origins
        or request.headers.get("x-skipq-csrf") != "1"
    ):
        raise HTTPException(403, "Request origin or CSRF proof rejected")


def load_login(db: Session, claims: dict, *, auth_kind: str) -> tuple[LoginSession, User]:
    row = db.execute(
        sa.select(LoginSession, User)
        .join(User, (User.id == LoginSession.user_id) & (User.shop_id == LoginSession.shop_id))
        .join(Shop, Shop.id == LoginSession.shop_id)
        .where(
            LoginSession.id == claims["sid"],
            LoginSession.user_id == claims["sub"],
            LoginSession.shop_id == claims["shop_id"],
            LoginSession.revoked_at.is_(None),
            LoginSession.expires_at > utc_now(),
            User.enabled,
            Shop.active,
        )
    ).one_or_none()
    if row is None:
        raise invalid_credentials()
    login, user = row
    owner_login = user.role == Role.OWNER and login.device_id is None
    staff_login = user.role in (Role.CASHIER, Role.KITCHEN) and login.device_id is not None
    if not ((auth_kind == "owner" and owner_login) or (auth_kind == "staff" and staff_login)):
        raise invalid_credentials()
    return login, user


def bound_device_predicate(shop_id: str | None, credential: str | None):
    if not credential or len(credential) > 128:
        raise invalid_credentials()
    predicates = [
        DeviceSession.credential_digest == digest(credential),
        DeviceSession.kind == "STAFF",
        DeviceSession.revoked_at.is_(None),
        DeviceSession.expires_at > utc_now(),
    ]
    if shop_id is not None:
        predicates.append(DeviceSession.shop_id == shop_id)
    return predicates


def owner_principal(request: Request, db: Database) -> Principal:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        raise invalid_credentials()
    claims = decode_jwt(request.app.state.settings, token, "owner-access")
    login, user = load_login(db, claims, auth_kind="owner")
    return Principal(Role.OWNER, user.shop_id, login.id, user.id)


def staff_principal(request: HTTPConnection, db: Database) -> Principal:
    claims = decode_jwt(request.app.state.settings, request.cookies.get(STAFF_COOKIE), "staff")
    login, user = load_login(db, claims, auth_kind="staff")
    device = db.scalar(sa.select(DeviceSession.id).where(
        DeviceSession.id == login.device_id,
        *bound_device_predicate(user.shop_id, request.cookies.get(DEVICE_COOKIE)),
    ))
    if device is None:
        raise invalid_credentials()
    return Principal(Role(user.role), user.shop_id, login.id, user.id)


def customer_by_cookie(
    db: Session, credential: str | None, *, shop_id: str | None = None, touch: bool = True,
) -> DeviceSession | None:
    if not credential or len(credential) > 128:
        return None
    now = utc_now()
    predicates = [
        DeviceSession.credential_digest == digest(credential),
        DeviceSession.kind == "CUSTOMER",
        DeviceSession.revoked_at.is_(None),
        DeviceSession.expires_at > now,
        sa.exists().where(Shop.id == DeviceSession.shop_id, Shop.active),
    ]
    if shop_id is not None:
        predicates.append(DeviceSession.shop_id == shop_id)
    if not touch:
        return db.scalar(sa.select(DeviceSession).where(*predicates))
    return db.scalar(
        sa.update(DeviceSession).where(*predicates)
        .values(expires_at=now + KIOSK_TTL).returning(DeviceSession)
    )


def customer_principal(request: Request, response: Response, db: Database) -> Principal:
    rate_limit(db, request, "customer-session", 120)
    credential = request.cookies.get(CUSTOMER_COOKIE)
    session = customer_by_cookie(db, credential)
    if session is None:
        raise invalid_credentials()
    principal = Principal(Role.CUSTOMER, session.shop_id, session.id)
    db.commit()
    set_cookie(response, CUSTOMER_COOKIE, credential, KIOSK_TTL, ORDER_PATH)
    return principal


def require_owned_order(db: Session, principal: Principal, order_id: str) -> Order:
    principal.require("orders.own")
    order = db.scalar(sa.select(Order).where(
        Order.id == order_id, Order.shop_id == principal.shop_id,
        Order.customer_session_id == principal.session_id,
    ))
    if order is None:
        raise HTTPException(404, "Resource not found")
    return order
