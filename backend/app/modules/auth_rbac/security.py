import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from secrets import token_urlsafe

import jwt
import sqlalchemy as sa
from fastapi import HTTPException, Request
from pwdlib import PasswordHash
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection
from starlette.responses import Response

from app.config import Settings
from app.db import utc_now
from app.models import AuditLog

from .models import AuthRateLimit

OWNER_ACCESS_TTL = timedelta(minutes=10)
OWNER_REFRESH_TTL = timedelta(days=7)
STAFF_TTL = timedelta(hours=8)
DEVICE_TTL = timedelta(days=30)
PAIR_TTL = timedelta(minutes=10)
KIOSK_TTL = timedelta(minutes=2)
QR_MAX_TTL = timedelta(days=365)
PIN_LOCK_TTL = timedelta(minutes=15)
ISSUER = "skipq"

REFRESH_COOKIE = "__Secure-skipq-refresh"
DEVICE_COOKIE = "__Secure-skipq-device"
STAFF_COOKIE = "__Secure-skipq-staff"
CUSTOMER_COOKIE = "__Secure-skipq-customer"
REFRESH_PATH = "/api/admin/auth"
POS_PATH = "/"
ORDER_PATH = "/"

PASSWORD_HASH = PasswordHash.recommended()
DUMMY_HASH = PASSWORD_HASH.hash(token_urlsafe(32))


class Role(StrEnum):
    OWNER = "OWNER"
    CASHIER = "CASHIER"
    KITCHEN = "KITCHEN"
    CUSTOMER = "CUSTOMER"


ACCESS = {
    Role.OWNER: frozenset({
        "owner.session", "analytics.read", "menu.manage", "staff.manage", "devices.manage",
        "payment-settings.manage", "audit.read", "reconciliation.read", "orders.void",
        "customer-qr.issue",
    }),
    Role.CASHIER: frozenset({
        "pos.session", "queue.read", "menu.pos.read", "menu.stock", "orders.cash-approval",
        "orders.void", "mock.credit",
    }),
    Role.KITCHEN: frozenset({"pos.session", "queue.read", "orders.fulfill"}),
    Role.CUSTOMER: frozenset({"customer.session", "menu.public.read", "orders.own"}),
}


@dataclass(frozen=True)
class Principal:
    role: Role
    shop_id: str
    session_id: str
    user_id: str | None = None

    def require(self, permission: str) -> None:
        if permission not in ACCESS[self.role]:
            raise HTTPException(403, "Action not permitted")

    def require_shop(self, shop_id: str) -> None:
        if self.shop_id != shop_id:
            raise HTTPException(404, "Resource not found")


def invalid_credentials() -> HTTPException:
    return HTTPException(401, "Invalid or expired credentials")


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def keyed_digest(settings: Settings, context: str, value: str) -> str:
    key = settings.qr_hmac_secret.get_secret_value().encode()
    return hmac.new(key, f"skipq:{context}:{value}".encode(), hashlib.sha256).hexdigest()


def sign_customer_qr(settings: Settings, shop_id: str, expires_at: int) -> str:
    return keyed_digest(settings, "customer-qr", f"{shop_id}:{expires_at}")


def qr_is_valid(settings: Settings, shop_id: str, expiry: int, signature: str) -> bool:
    now = utc_now()
    if expiry <= int(now.timestamp()) or expiry > int((now + QR_MAX_TTL).timestamp()):
        return False
    return hmac.compare_digest(signature, sign_customer_qr(settings, shop_id, expiry))


def issue_jwt(settings: Settings, claims: dict, kind: str, until: datetime) -> str:
    return jwt.encode(
        {
            **claims, "iss": ISSUER, "aud": f"skipq:{kind}", "iat": utc_now(),
            "exp": until, "jti": token_urlsafe(16),
        },
        settings.jwt_secret.get_secret_value(), algorithm="HS256",
    )


def decode_jwt(settings: Settings, token: str | None, kind: str) -> dict:
    if not token or len(token) > 2048:
        raise invalid_credentials()
    try:
        claims = jwt.decode(
            token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"],
            issuer=ISSUER, audience=f"skipq:{kind}",
            options={"require": ["exp", "iat", "sub", "sid", "shop_id", "jti"]},
        )
        if not all(isinstance(claims[key], str) for key in ("sub", "sid", "shop_id")):
            raise invalid_credentials()
        return claims
    except jwt.InvalidTokenError as error:
        raise invalid_credentials() from error


def set_cookie(response: Response, name: str, value: str, lifetime: timedelta, path: str) -> None:
    response.set_cookie(
        name, value, max_age=int(lifetime.total_seconds()), path=path,
        secure=True, httponly=True, samesite="strict",
    )


def clear_cookie(response: Response, name: str, path: str) -> None:
    response.delete_cookie(name, path=path, secure=True, httponly=True, samesite="strict")


def rate_limit(db: Session, request: HTTPConnection, action: str, limit: int) -> None:
    # Only use the peer reported by the ASGI server and its trusted proxy configuration.
    identity = request.client.host if request.client else "unknown"
    settings = request.app.state.settings
    window = int(utc_now().timestamp()) // 60
    table = AuthRateLimit.__table__
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(table).values(
        action=action, ip_digest=keyed_digest(settings, "rate-limit-ip", identity),
        window=window, hits=1,
    )
    result = db.execute(
        statement.on_conflict_do_update(
            index_elements=[table.c.action, table.c.ip_digest],
            set_={
                "window": window,
                "hits": sa.case((table.c.window == window, table.c.hits + 1), else_=1),
            },
        ).returning(table.c.hits)
    ).scalar_one()
    db.commit()
    if result > limit:
        raise HTTPException(429, "Too many attempts", headers={"Retry-After": "60"})


def audit(
    db: Session, request: Request, shop_id: str, action: str, target_type: str,
    target_id: str | None = None, *, actor_user_id: str | None = None,
    session_id: str | None = None, after: dict | None = None,
) -> None:
    db.add(AuditLog(
        shop_id=shop_id, action=action, target_type=target_type, target_id=target_id,
        actor_user_id=actor_user_id, session_id=session_id,
        request_id=request.state.request_id, after=after,
    ))
