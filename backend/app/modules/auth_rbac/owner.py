import hmac
import logging
import re
import unicodedata
from datetime import timedelta
from secrets import randbelow, token_hex
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db import utc_now
from app.models import MenuCategory, MenuItem, Shop, User, new_id
from app.modules.menu_catalog.starter import starter_categories, starter_items

from .dependencies import Database, load_login, owner_principal, require_browser_proof
from .models import LoginSession, OwnerOtp, RegisteredOwnerContact
from .schemas import OwnerLogin, OwnerRegistration, VerifyOtp
from .security import (
    DUMMY_HASH, OWNER_ACCESS_TTL, OWNER_REFRESH_TTL, PASSWORD_HASH, REFRESH_COOKIE,
    REFRESH_PATH, Principal, Role, audit, clear_cookie, decode_jwt,
    invalid_credentials, issue_jwt, keyed_digest, rate_limit, set_cookie,
)

router = APIRouter(prefix="/api/admin/auth", tags=["owner auth"])
browser = [Depends(require_browser_proof)]
Owner = Annotated[Principal, Depends(owner_principal)]
logger = logging.getLogger("uvicorn.error")
OTP_TTL = timedelta(minutes=5)
REGISTRATIONS_PER_MINUTE = 5


def _tokens(request: Request, response: Response, login: LoginSession, generation: int) -> dict:
    settings = request.app.state.settings
    claims = {"sid": login.id, "sub": login.user_id, "shop_id": login.shop_id}
    access = issue_jwt(settings, claims, "owner-access", utc_now() + OWNER_ACCESS_TTL)
    refresh = issue_jwt(
        settings, {**claims, "generation": generation}, "owner-refresh", login.expires_at
    )
    set_cookie(response, REFRESH_COOKIE, refresh, login.expires_at - utc_now(), REFRESH_PATH)
    return {"access_token": access, "token_type": "bearer", "role": "OWNER", "shop_id": login.shop_id}


def _open_login(db: Database, request: Request, response: Response, user: User) -> dict:
    login = LoginSession(user_id=user.id, shop_id=user.shop_id, expires_at=utc_now() + OWNER_REFRESH_TTL)
    db.add(login)
    db.flush()
    audit(db, request, user.shop_id, "OWNER_LOGIN", "user", user.id, actor_user_id=user.id)
    result = _tokens(request, response, login, 0)
    db.commit()
    return result


def _limit_registration(request: Request, db: Database) -> None:
    rate_limit(db, request, "owner-register", REGISTRATIONS_PER_MINUTE)


def _create_shop(db: Database, name: str, with_menu: bool) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:32].rstrip("-") or "shop"
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    table = Shop.__table__
    for attempt in range(5):
        candidate = slug if attempt == 0 else f"{slug[:19].rstrip('-')}-{token_hex(6)}"
        statement = insert(table).values(id=candidate, name=name, catalog_revision=int(with_menu))
        created = db.scalar(statement.on_conflict_do_nothing(index_elements=[table.c.id]).returning(table.c.id))
        if created is not None:
            return created
    raise HTTPException(503, "Could not assign a shop ID. Please try again.")


@router.post("/register", status_code=201, dependencies=[*browser, Depends(_limit_registration)])
def register(body: OwnerRegistration, request: Request, response: Response, db: Database):
    contact_field = "email" if "@" in body.email_or_phone else "phone"
    password_hash = PASSWORD_HASH.hash(body.password)
    table = RegisteredOwnerContact.__table__
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(table).values(contact=body.email_or_phone)
    reserved = db.scalar(statement.on_conflict_do_nothing(index_elements=[table.c.contact]).returning(table.c.contact))
    existing = reserved is not None and db.scalar(sa.select(User.id).where(
        User.role == Role.OWNER, getattr(User, contact_field) == body.email_or_phone,
    ).limit(1))
    if reserved is None or existing:
        raise HTTPException(409, "An Owner already uses this email or phone.")

    shop_id = _create_shop(db, body.shop_name, body.seed_sample_menu)
    user = User(shop_id=shop_id, role=Role.OWNER, display_name=body.owner_name, password_hash=password_hash,
                **{contact_field: body.email_or_phone})
    db.add(user)
    db.flush()
    if body.seed_sample_menu:
        db.add_all(MenuCategory(**category) for category in starter_categories(shop_id))
        db.add_all(MenuItem(catalog_revision=1, **item) for _, item in starter_items(shop_id))
    audit(db, request, shop_id, "SHOP_REGISTERED", "shop", shop_id, actor_user_id=user.id,
          after={"seed_sample_menu": body.seed_sample_menu})
    return _open_login(db, request, response, user)


@router.post("/login", dependencies=browser)
def login(body: OwnerLogin, request: Request, response: Response, db: Database):
    rate_limit(db, request, "owner-login", 12)
    shop = db.scalar(sa.select(Shop).where(Shop.id == body.shop_id, Shop.active))
    user = None
    if shop is not None:
        user = db.scalar(sa.select(User).where(
            User.shop_id == shop.id, User.role == Role.OWNER, User.enabled,
            sa.or_(User.email == body.identifier, User.phone == body.identifier),
        ))
    hashed = user.password_hash if user else DUMMY_HASH
    valid = PASSWORD_HASH.verify(body.password, hashed)
    if not (valid and user):
        if shop is not None:
            audit(db, request, shop.id, "OWNER_LOGIN_DENIED", "user")
            db.commit()
        raise invalid_credentials()
    if not user.otp_enabled:
        return _open_login(db, request, response, user)

    settings = request.app.state.settings
    if not (settings.app_env == "development" and settings.dev_console_otp):
        raise HTTPException(503, "OTP delivery is unavailable")
    challenge_id = new_id()
    code = f"{randbelow(1_000_000):06d}"
    db.add(OwnerOtp(
        id=challenge_id, shop_id=user.shop_id, user_id=user.id,
        code_digest=keyed_digest(settings, "owner-otp", f"{challenge_id}:{code}"),
        expires_at=utc_now() + OTP_TTL,
    ))
    db.commit()
    logger.info("Local Owner OTP for challenge %s: %s", challenge_id, code)
    response.status_code = 202
    return {"challenge_id": challenge_id, "expires_in": int(OTP_TTL.total_seconds())}


@router.post("/otp", dependencies=browser)
def verify_otp(body: VerifyOtp, request: Request, response: Response, db: Database):
    rate_limit(db, request, "owner-otp", 12)
    settings = request.app.state.settings
    if not (settings.app_env == "development" and settings.dev_console_otp):
        raise invalid_credentials()
    now = utc_now()
    challenge = db.scalar(sa.update(OwnerOtp).where(
        OwnerOtp.id == body.challenge_id, OwnerOtp.consumed_at.is_(None),
        OwnerOtp.expires_at > now, OwnerOtp.attempts < 5,
    ).values(attempts=OwnerOtp.attempts + 1).returning(OwnerOtp))
    if challenge is None:
        raise invalid_credentials()
    expected = keyed_digest(settings, "owner-otp", f"{challenge.id}:{body.code}")
    if not hmac.compare_digest(challenge.code_digest, expected):
        audit(db, request, challenge.shop_id, "OWNER_OTP_DENIED", "user")
        db.commit()
        raise invalid_credentials()
    user = db.scalar(sa.select(User).join(Shop, Shop.id == User.shop_id).where(
        User.id == challenge.user_id, User.shop_id == challenge.shop_id,
        User.role == Role.OWNER, User.enabled, User.otp_enabled, Shop.active,
    ))
    if user is None:
        raise invalid_credentials()
    challenge.consumed_at = now
    return _open_login(db, request, response, user)


@router.post("/refresh", dependencies=browser)
def refresh(request: Request, response: Response, db: Database):
    rate_limit(db, request, "owner-refresh", 30)
    claims = decode_jwt(request.app.state.settings, request.cookies.get(REFRESH_COOKIE), "owner-refresh")
    login, user = load_login(db, claims, auth_kind="owner")
    generation = claims.get("generation")
    if type(generation) is not int or generation < 0:
        raise invalid_credentials()
    now = utc_now()
    next_generation = db.scalar(sa.update(LoginSession).where(
        LoginSession.id == login.id, LoginSession.shop_id == user.shop_id,
        LoginSession.revoked_at.is_(None), LoginSession.expires_at > now,
        LoginSession.refresh_generation == generation,
    ).values(refresh_generation=generation + 1).returning(LoginSession.refresh_generation))
    if next_generation is None:
        db.execute(sa.update(LoginSession).where(
            LoginSession.id == login.id, LoginSession.shop_id == user.shop_id,
            LoginSession.revoked_at.is_(None),
        ).values(revoked_at=now))
        audit(db, request, user.shop_id, "OWNER_REFRESH_REUSE", "user", user.id, actor_user_id=user.id)
        db.commit()
        raise invalid_credentials()
    result = _tokens(request, response, login, next_generation)
    db.commit()
    return result


@router.post("/logout", status_code=204, dependencies=browser)
def logout(request: Request, response: Response, db: Database):
    cookie = request.cookies.get(REFRESH_COOKIE)
    if cookie:
        rate_limit(db, request, "owner-logout", 30)
        try:
            claims = decode_jwt(request.app.state.settings, cookie, "owner-refresh")
            login, user = load_login(db, claims, auth_kind="owner")
        except HTTPException as error:
            if error.status_code != 401:
                raise
        else:
            login.revoked_at = utc_now()
            audit(db, request, user.shop_id, "OWNER_LOGOUT", "user", user.id, actor_user_id=user.id)
            db.commit()
    clear_cookie(response, REFRESH_COOKIE, REFRESH_PATH)


@router.get("/session")
def session(principal: Owner):
    principal.require("owner.session")
    return {"shop_id": principal.shop_id, "user_id": principal.user_id, "role": principal.role}
