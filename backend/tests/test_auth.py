import logging
from datetime import timedelta
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.db import make_engine, utc_now
from app.main import create_app
from app.models import AuditLog, DeviceSession, Order, Shop, User
from app.modules.auth_rbac import owner as owner_auth, security
from app.modules.auth_rbac.admin import decrypt_gateway_credentials
from app.modules.auth_rbac.security import (
    CUSTOMER_COOKIE, DEVICE_COOKIE, PASSWORD_HASH, REFRESH_COOKIE, REFRESH_PATH,
    STAFF_COOKIE, Role, ACCESS, digest, sign_customer_qr,
)

ORIGIN = "https://pos.skipq.test"
BASE = "https://api.skipq.test"
BROWSER = {"Origin": ORIGIN, "X-SkipQ-CSRF": "1"}
SHOP = "first-shop"
OTHER = "second-shop"
EMAIL = "owner@example.test"
PASSWORD = "test password for the owner"
REGISTER = "/api/admin/auth/register"
REGISTRATION = {
    "shop_name": "  Chai & Snacks  ", "owner_name": "  Anu Rao  ",
    "email_or_phone": " New.Owner@Example.Test ", "password": "Local chai password 42!",
}


@pytest.fixture
def context(monkeypatch, tmp_path):
    url = sa.URL.create("sqlite", database=str(tmp_path / "auth.db"))
    url_text = url.render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url_text)
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    settings = Settings(
        _env_file=None, database_url=url_text, allowed_origins=ORIGIN,
        jwt_secret=token_urlsafe(48), qr_hmac_secret=token_urlsafe(48),
        gateway_encryption_key=Fernet.generate_key().decode(),
    )
    engine = make_engine(url)
    hashed = PASSWORD_HASH.hash(PASSWORD)
    with engine.begin() as conn:
        conn.execute(Shop.__table__.insert(), [
            {"id": SHOP, "name": "First"}, {"id": OTHER, "name": "Second"},
        ])
        conn.execute(User.__table__.insert(), [
            {"id": "first-owner", "shop_id": SHOP, "role": "OWNER",
             "email": EMAIL, "phone": "+919000000000", "password_hash": hashed},
            {"id": "second-owner", "shop_id": OTHER, "role": "OWNER",
             "email": EMAIL, "phone": "+919000000000", "password_hash": hashed},
        ])
    try:
        yield settings, engine
    finally:
        engine.dispose()


@pytest.fixture
def client(context):
    settings, _ = context
    with TestClient(create_app(settings), base_url=BASE, headers=BROWSER) as browser:
        yield browser


def login(client, shop=SHOP, identifier=EMAIL):
    return client.post("/api/admin/auth/login", json={
        "shop_id": shop, "identifier": identifier, "password": PASSWORD,
    })


def owner_headers(client, shop=SHOP):
    response = login(client, shop)
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def enroll(client, owner, shop=SHOP, role="CASHIER"):
    create = client.post("/api/admin/staff", headers=owner, json={"role": role, "pin": "2846"})
    assert create.status_code == 201, create.text
    staff_id = create.json()["id"]
    device = client.post("/api/admin/devices", headers=owner)
    assert device.status_code == 201, device.text
    enrollment = device.json()
    pairing = {"enrollment_code": enrollment["enrollment_code"]}
    wrong_shop = OTHER if shop == SHOP else SHOP
    assert client.post("/api/pos/auth/pair", json={**pairing, "shop_id": wrong_shop}).status_code == 401
    resp = client.post("/api/pos/auth/pair", json=pairing)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"shop_id": shop, "device_id": enrollment["device_id"]}
    assert client.post("/api/pos/auth/pair", json=pairing).status_code == 401
    return staff_id, enrollment["device_id"]


def test_registration_opens_owner_session_and_seeds_catalog(client, context):
    response = client.post(REGISTER, json=REGISTRATION)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["role"] == "OWNER" and result["shop_id"] == "chai-snacks"
    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict", f"path={REFRESH_PATH}"))
    headers = {"Authorization": "Bearer " + result["access_token"]}
    assert client.get("/api/admin/auth/session", headers=headers).json()["shop_id"] == "chai-snacks"
    menu = client.get("/api/admin/menu", headers=headers).json()
    assert menu["catalog_revision"] == 1 and len(menu["items"]) == 6
    assert [category["name"] for category in menu["categories"]] == ["Teas", "Snacks"]
    assert any("adrak chai" in item["aliases"] for item in menu["items"])
    assert client.post("/api/admin/auth/refresh").status_code == 200
    assert client.post("/api/admin/auth/login", json={
        "shop_id": "chai-snacks", "identifier": "new.owner@example.test", "password": REGISTRATION["password"],
    }).status_code == 200
    with context[1].connect() as conn:
        user = conn.execute(sa.select(User.__table__).where(User.shop_id == "chai-snacks")).one()
        assert user.display_name == "Anu Rao" and user.email == "new.owner@example.test"
        assert user.password_hash != REGISTRATION["password"]
        entries = conn.execute(sa.select(AuditLog.action, AuditLog.actor_user_id).where(
            AuditLog.shop_id == "chai-snacks",
        )).all()
    assert ("SHOP_REGISTERED", user.id) in entries


@pytest.mark.parametrize("first,duplicate", [
    ("new@example.test", " New@Example.Test "), ("+91 91111-11111", "+919111111111"),
])
def test_registration_rejects_duplicate_contact_and_disambiguates_shop_name(client, first, duplicate):
    def register(contact):
        return client.post(REGISTER, json={**REGISTRATION, "email_or_phone": contact, "seed_sample_menu": False})

    original = register(first)
    assert original.status_code == 201
    assert register(duplicate).status_code == 409
    assert register(EMAIL).status_code == 409
    assert register("+91 90000-00000").status_code == 409
    second = register("another@example.test")
    assert second.status_code == 201
    result = second.json()
    assert result["shop_id"].startswith("chai-snacks-") and len(result["shop_id"]) <= 32
    headers = {"Authorization": "Bearer " + result["access_token"]}
    assert client.get("/api/admin/menu", headers=headers).json() == {
        "catalog_revision": 0, "shop_name": "Chai & Snacks", "items": [], "categories": [],
    }


def test_registration_validates_and_limits_attempts_per_ip(client, context, monkeypatch):
    now = utc_now()
    monkeypatch.setattr(security, "utc_now", lambda: now)
    assert client.post(REGISTER, json=REGISTRATION, headers={"Origin": "https://untrusted.test"}).status_code == 403
    for overrides in (
        {"password": "letters only"}, {"password": "short2!"}, {"email_or_phone": "no contact"},
        {"shop_name": "   "}, {"seed_sample_menu": "true"},
    ):
        response = client.post(REGISTER, json={**REGISTRATION, **overrides})
        assert response.status_code == 422
        assert REGISTRATION["password"] not in response.text
    blocked = client.post(REGISTER, json=REGISTRATION, headers={"X-Forwarded-For": "198.51.100.5"})
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "60"
    with TestClient(create_app(context[0]), base_url=BASE, headers=BROWSER, client=("198.51.100.5", 50001)) as other:
        assert other.post(REGISTER, json=REGISTRATION).status_code == 201


def test_failed_registration_rolls_back_shop_and_allows_retry(client, context, monkeypatch):
    def fail_login(*_args):
        raise HTTPException(503, "Could not open a session")

    with monkeypatch.context() as patch:
        patch.setattr(owner_auth, "_open_login", fail_login)
        assert client.post(REGISTER, json=REGISTRATION).status_code == 503

    with context[1].connect() as conn:
        assert conn.scalar(sa.select(Shop.id).where(Shop.id == "chai-snacks")) is None
    assert client.post(REGISTER, json=REGISTRATION).json()["shop_id"] == "chai-snacks"


def test_owner_rotation_replay_and_logout(client, context):
    headers = owner_headers(client)
    valid = client.get("/api/admin/auth/session", headers=headers)
    assert valid.json()["shop_id"] == SHOP
    assert login(client, identifier="+91 90000-00000").status_code == 200
    # Start a fresh family for the replay assertions.
    headers = owner_headers(client)
    old = client.cookies[REFRESH_COOKIE]
    rotation = client.post("/api/admin/auth/refresh")
    assert rotation.status_code == 200, rotation.text
    cookie = rotation.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict"))
    fresh = client.cookies[REFRESH_COOKIE]
    assert fresh != old
    client.cookies.set(REFRESH_COOKIE, old, domain="api.skipq.test", path=REFRESH_PATH)
    assert client.post("/api/admin/auth/refresh").status_code == 401
    client.cookies.set(REFRESH_COOKIE, fresh, domain="api.skipq.test", path=REFRESH_PATH)
    assert client.post("/api/admin/auth/refresh").status_code == 401
    assert client.get("/api/admin/auth/session", headers=headers).status_code == 401

    headers = owner_headers(client)
    assert client.post("/api/admin/auth/logout").status_code == 204
    assert client.get("/api/admin/auth/session", headers=headers).status_code == 401
    with context[1].connect() as conn:
        actions = conn.scalars(sa.select(AuditLog.action)).all()
    assert "OWNER_REFRESH_REUSE" in actions and "OWNER_LOGOUT" in actions


def test_origin_preflight_csrf_and_validation_redacts_body(client, context):
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "x-skipq-csrf, content-type",
    }
    good = client.options("/api/admin/auth/login", headers=preflight)
    assert good.status_code == 200
    assert good.headers["access-control-allow-origin"] == ORIGIN
    assert good.headers["access-control-allow-credentials"] == "true"
    assert client.options("/api/admin/auth/login", headers={
        **preflight, "Origin": "https://untrusted.test",
    }).status_code == 400
    assert client.post("/api/admin/auth/login", headers={"X-SkipQ-CSRF": ""}, json={
        "shop_id": SHOP, "identifier": EMAIL, "password": PASSWORD,
    }).status_code == 403
    flooded_value = "sensitive-" * 15
    invalid = client.post("/api/admin/auth/login", json={
        "shop_id": SHOP, "identifier": EMAIL, "password": flooded_value,
    })
    assert invalid.status_code == 422
    assert flooded_value not in invalid.text
    with pytest.raises(ValueError, match="explicit"):
        create_app(context[0].model_copy(update={"allowed_origins": "*"}))


def test_otp_is_single_use_and_console_local(context, monkeypatch, caplog):
    settings, engine = context
    with engine.begin() as conn:
        conn.execute(sa.update(User).where(User.id == "first-owner").values(otp_enabled=True))

    with TestClient(create_app(settings), base_url=BASE, headers=BROWSER) as production:
        assert login(production).status_code == 503

    local = settings.model_copy(update={"app_env": "development", "dev_console_otp": True})
    monkeypatch.setattr("app.modules.auth_rbac.owner.randbelow", lambda _: 123456)
    with TestClient(create_app(local), base_url=BASE, headers=BROWSER) as browser:
        with caplog.at_level(logging.INFO, logger="uvicorn.error"):
            pending = login(browser)
        assert pending.status_code == 202
        assert "123456" in caplog.text and "123456" not in pending.text
        assert REFRESH_COOKIE not in browser.cookies
        challenge = pending.json()["challenge_id"]
        assert browser.post("/api/admin/auth/otp", json={
            "challenge_id": challenge, "code": "000001",
        }).status_code == 401
        correct = {"challenge_id": challenge, "code": "123456"}
        assert browser.post("/api/admin/auth/otp", json=correct).status_code == 200
        assert browser.post("/api/admin/auth/otp", json=correct).status_code == 401
        response = browser.get("/api/admin/audit-logs", headers={
            "Authorization": "Bearer " + browser.post("/api/admin/auth/refresh").json()["access_token"]
        })
        assert response.status_code == 200
        assert "123456" not in response.text


def test_staff_binding_roles_revocation_and_cross_tenant_access(client, context):
    device_path = "/api/pos/auth/device"
    assert client.get(device_path).status_code == 401
    first_owner = owner_headers(client)
    staff_id, device_id = enroll(client, first_owner)
    assert client.get(device_path).json() == {"shop_id": SHOP, "shop_name": "First"}
    assert client.get("/api/pos/auth/session").status_code == 401
    assert client.get("/api/pos/queue").status_code == 401
    payload = {"shop_id": SHOP, "staff_id": staff_id, "pin": "2846"}
    assert client.post("/api/pos/auth/login", json={**payload, "shop_id": OTHER}).status_code == 401
    connected = client.post("/api/pos/auth/login", json=payload)
    assert connected.status_code == 200, connected.text
    assert connected.json()["role"] == "CASHIER"
    assert client.get("/api/pos/auth/session").status_code == 200
    assert client.get("/api/admin/staff").status_code == 401

    with TestClient(create_app(context[0]), base_url=BASE, headers=BROWSER) as unpaired:
        unpaired.cookies.set(STAFF_COOKIE, client.cookies[STAFF_COOKIE])
        assert unpaired.get(device_path).status_code == 401
        assert unpaired.get("/api/pos/auth/session").status_code == 401
        assert unpaired.post("/api/pos/auth/login", json=payload).status_code == 401
        other_owner = owner_headers(unpaired, OTHER)
        assert unpaired.patch(f"/api/admin/staff/{staff_id}", headers=other_owner, json={
            "enabled": False,
        }).status_code == 404
        assert unpaired.delete(f"/api/admin/devices/{device_id}", headers=other_owner).status_code == 404

    assert client.delete(f"/api/admin/devices/{device_id}", headers=first_owner).status_code == 204
    assert client.get(device_path).status_code == 401
    assert client.get("/api/pos/auth/session").status_code == 401
    assert "orders.cash-approval" in ACCESS[Role.CASHIER]
    assert "orders.cash-approval" not in ACCESS[Role.OWNER]
    assert "orders.cash-approval" not in ACCESS[Role.KITCHEN]


def test_pin_lockout_persists_after_restart_and_blocks_correct_pin(client, context):
    settings, engine = context
    owner = owner_headers(client)
    staff_id, device_id = enroll(client, owner, role="KITCHEN")
    attempt = {"shop_id": SHOP, "staff_id": staff_id, "pin": "1111"}
    for _ in range(5):
        assert client.post("/api/pos/auth/login", json=attempt).status_code == 401

    with TestClient(create_app(settings), base_url=BASE, headers=BROWSER) as restarted:
        restarted.cookies.set(DEVICE_COOKIE, client.cookies[DEVICE_COOKIE])
        attempt["pin"] = "2846"
        assert restarted.post("/api/pos/auth/login", json=attempt).status_code == 401
        with engine.begin() as conn:
            failed, locked = conn.execute(sa.select(DeviceSession.failed_attempts, DeviceSession.locked_until)
                                          .where(DeviceSession.id == device_id)).one()
            assert failed == 5 and locked > utc_now()
            conn.execute(sa.update(DeviceSession).where(DeviceSession.id == device_id)
                         .values(locked_until=utc_now() - timedelta(seconds=1)))
        open_session = restarted.post("/api/pos/auth/login", json=attempt)
        assert open_session.status_code == 200, open_session.text
        assert open_session.json()["role"] == "KITCHEN"
        assert restarted.post("/api/pos/auth/logout").status_code == 204
        assert restarted.get("/api/pos/auth/session").status_code == 401
        assert restarted.get("/api/pos/auth/device").json() == {"shop_id": SHOP, "shop_name": "First"}
        with engine.begin() as conn:
            conn.execute(sa.update(DeviceSession).where(DeviceSession.id == device_id)
                         .values(expires_at=utc_now() - timedelta(seconds=1)))
        assert restarted.get("/api/pos/auth/device").status_code == 401


def test_customer_qr_scope_and_kiosk_idle_timeout(client, context):
    settings, engine = context
    headers = owner_headers(client)
    qr = client.post("/api/admin/customer-qr", headers=headers, json={"valid_for_seconds": 300})
    assert qr.status_code == 200
    claims = parse_qs(urlsplit(qr.json()["url"]).query)
    payload = {"shop_id": SHOP, "exp": int(claims["exp"][0]), "sig": claims["sig"][0]}
    assert client.post("/api/order/session", json={**payload, "shop_id": OTHER}).status_code == 401
    past = int((utc_now() - timedelta(seconds=1)).timestamp())
    assert client.post("/api/order/session", json={
        "shop_id": SHOP, "exp": past, "sig": sign_customer_qr(settings, SHOP, past),
    }).status_code == 401
    assert client.post("/api/order/session", json=payload).status_code == 200
    credential = client.cookies[CUSTOMER_COOKIE]
    with engine.begin() as conn:
        session_id = conn.scalar(sa.select(DeviceSession.id).where(
            DeviceSession.credential_digest == digest(credential),
        ))
        conn.execute(sa.insert(Order), {"shop_id": SHOP, "id": "owned", "customer_session_id": session_id})
        conn.execute(sa.insert(DeviceSession), {
            "shop_id": SHOP, "id": "different", "kind": "CUSTOMER",
            "credential_digest": "another-digest", "expires_at": utc_now() + timedelta(minutes=2),
        })
        conn.execute(sa.insert(Order), {"shop_id": SHOP, "id": "not-owned", "customer_session_id": "different"})
    assert client.get("/api/order/orders/owned").status_code == 200
    assert client.get("/api/order/orders/not-owned").status_code == 404
    assert client.post("/api/order/session", json=payload).status_code == 200
    assert credential == client.cookies[CUSTOMER_COOKIE]
    with engine.begin() as conn:
        conn.execute(sa.update(DeviceSession).where(DeviceSession.id == session_id)
                     .values(expires_at=utc_now() - timedelta(seconds=1)))
    assert client.get("/api/order/session").status_code == 401
    assert client.get("/api/order/orders/owned").status_code == 401


def test_gateway_credentials_are_write_only_and_audit_is_immutable(client, context):
    settings, engine = context
    headers = owner_headers(client)
    creds = {"account_id": "example-account", "key_id": "example-id", "key_secret": "example-secret", "webhook_secret": "example-webhook"}
    saved = client.put("/api/admin/payment-settings", headers=headers, json=creds)
    assert saved.status_code == 200
    read = client.get("/api/admin/payment-settings", headers=headers)
    assert read.json() == {"configured": True, "provider": "mock"}
    assert not any(secret in read.text or secret in saved.text for secret in creds.values())
    with engine.begin() as conn:
        ciphertext = conn.scalar(sa.select(Shop.gateway_credentials_ciphertext).where(Shop.id == SHOP))
        assert all(secret.encode() not in ciphertext for secret in creds.values())
        shop = Shop(id=SHOP, gateway_credentials_ciphertext=ciphertext)
        assert decrypt_gateway_credentials(shop, settings).model_dump() == creds
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(sa.update(AuditLog).values(action="CHANGED"))
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(sa.delete(AuditLog))
        row = conn.execute(sa.select(AuditLog.__table__).limit(1)).mappings().one()
        with pytest.raises(IntegrityError), conn.begin_nested():
            replacement = sa.insert(AuditLog.__table__).prefix_with("OR REPLACE")
            conn.execute(replacement.values(**dict(row, action="CHANGED")))
    audit = client.get("/api/admin/audit-logs", headers=headers)
    assert audit.status_code == 200
    assert "PAYMENT_SETTINGS_UPDATED" in audit.text and "example-secret" not in audit.text


def test_customer_entry_has_persistent_ip_rate_limit(client, context, monkeypatch):
    now = utc_now()
    monkeypatch.setattr("app.modules.auth_rbac.security.utc_now", lambda: now)
    invalid = {"shop_id": SHOP, "exp": 50000, "sig": "0" * 64}
    for _ in range(30):
        assert client.post("/api/order/session", json=invalid).status_code == 401
    with TestClient(create_app(context[0]), base_url=BASE, headers=BROWSER) as restarted:
        response = restarted.post("/api/order/session", json=invalid)
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "60"
