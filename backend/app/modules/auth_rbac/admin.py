import json
from secrets import token_urlsafe
from typing import Annotated
from urllib.parse import urlencode

import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.config import Settings
from app.db import utc_now
from app.models import AuditLog, DeviceSession, Shop, User

from .dependencies import Database, owner_principal, require_browser_proof
from .models import LoginSession
from .schemas import GatewaySettings, IssueEntry, NewStaff, StaffChange
from .security import (
    PAIR_TTL, PASSWORD_HASH, Principal, audit, digest, sign_customer_qr,
)

router = APIRouter(prefix="/api/admin", tags=["shop administration"])
browser = [Depends(require_browser_proof)]
Owner = Annotated[Principal, Depends(owner_principal)]


def _staff_info(user: User) -> dict:
    return {"id": user.id, "role": user.role, "enabled": user.enabled}


@router.get("/staff")
def list_staff(principal: Owner, db: Database):
    principal.require("staff.manage")
    users = db.scalars(sa.select(User).where(
        User.shop_id == principal.shop_id, User.role.in_(("CASHIER", "KITCHEN")),
    ).order_by(User.created_at, User.id)).all()
    return [_staff_info(user) for user in users]


@router.post("/staff", status_code=201, dependencies=browser)
def create_staff(body: NewStaff, request: Request, principal: Owner, db: Database):
    principal.require("staff.manage")
    user = User(shop_id=principal.shop_id, role=body.role, pin_hash=PASSWORD_HASH.hash(body.pin))
    db.add(user)
    db.flush()
    audit(db, request, principal.shop_id, "STAFF_CREATED", "user", user.id,
          actor_user_id=principal.user_id)
    result = _staff_info(user)
    db.commit()
    return result


@router.patch("/staff/{user_id}", dependencies=browser)
def change_staff(
    user_id: str, body: StaffChange, request: Request, principal: Owner, db: Database
):
    principal.require("staff.manage")
    user = db.scalar(sa.select(User).where(
        User.id == user_id, User.shop_id == principal.shop_id, User.role.in_(("CASHIER", "KITCHEN")),
    ))
    if user is None:
        raise HTTPException(404, "Resource not found")
    if body.pin is not None:
        user.pin_hash = PASSWORD_HASH.hash(body.pin)
    if body.enabled is not None:
        user.enabled = body.enabled
    if body.pin is not None or body.enabled is False:
        db.execute(sa.update(LoginSession).where(
            LoginSession.shop_id == principal.shop_id, LoginSession.user_id == user.id,
            LoginSession.revoked_at.is_(None),
        ).values(revoked_at=utc_now()))
    audit(db, request, principal.shop_id, "STAFF_UPDATED", "user", user.id,
          actor_user_id=principal.user_id)
    result = _staff_info(user)
    db.commit()
    return result


@router.post("/devices", status_code=201, dependencies=browser)
def enroll_device(request: Request, principal: Owner, db: Database):
    principal.require("devices.manage")
    enrollment_code = token_urlsafe(32)
    device = DeviceSession(
        shop_id=principal.shop_id, kind="STAFF",
        credential_digest=f"pair:{digest(enrollment_code)}",
        expires_at=utc_now() + PAIR_TTL,
    )
    db.add(device)
    db.flush()
    audit(db, request, principal.shop_id, "DEVICE_ENROLLED", "device", device.id,
          actor_user_id=principal.user_id, session_id=device.id)
    result = {
        "device_id": device.id, "enrollment_code": enrollment_code, "expires_at": device.expires_at
    }
    db.commit()
    return result


@router.delete("/devices/{device_id}", status_code=204, dependencies=browser)
def revoke_device(device_id: str, request: Request, principal: Owner, db: Database):
    principal.require("devices.manage")
    now = utc_now()
    device = db.scalar(sa.update(DeviceSession).where(
        DeviceSession.id == device_id, DeviceSession.shop_id == principal.shop_id,
        DeviceSession.kind == "STAFF",
    ).values(revoked_at=now).returning(DeviceSession.id))
    if device is None:
        raise HTTPException(404, "Resource not found")
    db.execute(sa.update(LoginSession).where(
        LoginSession.device_id == device, LoginSession.shop_id == principal.shop_id,
        LoginSession.revoked_at.is_(None),
    ).values(revoked_at=now))
    audit(db, request, principal.shop_id, "DEVICE_REVOKED", "device", device,
          actor_user_id=principal.user_id, session_id=device)
    db.commit()


@router.post("/customer-qr", dependencies=browser)
def issue_entry(body: IssueEntry, request: Request, principal: Owner):
    principal.require("customer-qr.issue")
    expiry = int(utc_now().timestamp()) + body.valid_for_seconds
    signature = sign_customer_qr(request.app.state.settings, principal.shop_id, expiry)
    query = urlencode({"sig": signature, "exp": expiry})
    return {"shop_id": principal.shop_id, "exp": expiry, "url": f"/order/{principal.shop_id}?{query}"}


def _gateway_cipher(settings: Settings) -> Fernet:
    key = settings.gateway_encryption_key.get_secret_value()
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as error:
        raise HTTPException(503, "Gateway encryption is unavailable") from error


def decrypt_gateway_credentials(shop: Shop, settings: Settings) -> GatewaySettings | None:
    if shop.gateway_credentials_ciphertext is None:
        return None
    try:
        wrapped = json.loads(_gateway_cipher(settings).decrypt(shop.gateway_credentials_ciphertext))
        if wrapped["shop_id"] == shop.id:
            return GatewaySettings.model_validate(wrapped["credentials"])
    except (InvalidToken, ValueError, KeyError, TypeError):
        pass
    raise HTTPException(503, "Gateway credentials are unavailable")


@router.get("/payment-settings")
def payment_settings(request: Request, principal: Owner, db: Database):
    principal.require("payment-settings.manage")
    ciphertext = db.scalar(sa.select(Shop.gateway_credentials_ciphertext).where(
        Shop.id == principal.shop_id,
    ))
    return {"configured": ciphertext is not None, "provider": request.app.state.settings.payment_provider}


@router.put("/payment-settings", dependencies=browser)
def save_payment_settings(
    body: GatewaySettings, request: Request, principal: Owner, db: Database
):
    principal.require("payment-settings.manage")
    settings = request.app.state.settings
    payload = json.dumps({"shop_id": principal.shop_id, "credentials": body.model_dump()})
    ciphertext = _gateway_cipher(settings).encrypt(payload.encode())
    db.execute(sa.update(Shop).where(Shop.id == principal.shop_id).values(
        gateway_credentials_ciphertext=ciphertext,
    ))
    audit(db, request, principal.shop_id, "PAYMENT_SETTINGS_UPDATED", "shop",
          principal.shop_id, actor_user_id=principal.user_id)
    db.commit()
    return {"configured": True, "provider": settings.payment_provider}


@router.get("/audit-logs")
def audit_logs(
    principal: Owner, db: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    principal.require("audit.read")
    rows = db.scalars(sa.select(AuditLog).where(
        AuditLog.shop_id == principal.shop_id,
    ).order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc()).offset(offset).limit(limit)).all()
    return [
        {
            "id": row.id, "action": row.action, "actor_user_id": row.actor_user_id,
            "target_type": row.target_type, "target_id": row.target_id,
            "occurred_at": row.occurred_at, "request_id": row.request_id,
        }
        for row in rows
    ]
