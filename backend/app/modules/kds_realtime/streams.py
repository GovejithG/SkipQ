import base64
import hmac
import json
import re
from collections import defaultdict
from dataclasses import dataclass

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import CheckoutAttempt, Order, OrderItem, Shop
from app.modules.auth_rbac.security import Principal, Role
from app.modules.order_pricing_engine.models import CommerceEvent
from app.modules.payment_webhooks.settlement import customer_status, order_data

REPLAY_WINDOW = 5000
BATCH_SIZE = 100
FULFILLMENT_STATES = ("PAID", "PREPARING", "READY")
CASHIER_EVENTS = ("cash_approval.requested", "cash_approval.closed", "menu.stock_changed")
ORDER_EVENTS = {"cash_approval.requested", "order.paid", "order.status_changed"}


@dataclass(frozen=True)
class Stream:
    principal: Principal
    settings: Settings
    order_id: str | None = None

    def associated_data(self) -> list[bytes]:
        return [json.dumps([
            self.principal.shop_id, self.principal.role,
            self.principal.session_id, self.order_id,
        ], separators=(",", ":")).encode()]

    def cipher(self) -> AESSIV:
        secret = self.settings.qr_hmac_secret.get_secret_value().encode()
        key = hmac.digest(secret, b"skipq:realtime-cursor:v1", "sha512")
        return AESSIV(key)

    def cursor(self, position: int) -> str:
        # Deterministic authenticated encryption makes each position stable per scope.
        value = self.cipher().encrypt(position.to_bytes(8, "big"), self.associated_data())
        return base64.urlsafe_b64encode(value).decode()

    def position(self, cursor: str) -> int:
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]{32}", cursor):
                raise ValueError
            token = base64.urlsafe_b64decode(cursor)
            return int.from_bytes(self.cipher().decrypt(token, self.associated_data()), "big")
        except (ValueError, InvalidTag):
            raise HTTPException(400, "Invalid stream cursor") from None


def ticket_items(db: Session, shop_id: str, order_ids: set[str]) -> dict[str, list[dict]]:
    by_order = defaultdict(list)
    if order_ids:
        lines = db.scalars(sa.select(OrderItem).where(
            OrderItem.shop_id == shop_id, OrderItem.order_id.in_(order_ids),
        ).order_by(OrderItem.order_id, OrderItem.id))
        for line in lines:
            by_order[line.order_id].append({
                "item_label": line.item_label, "quantity": line.quantity,
                "modifiers": line.modifiers, "takeaway": line.takeaway,
            })
    return by_order


def queue_snapshot(db: Session, principal: Principal) -> tuple[int, dict]:
    principal.require("queue.read")
    join = (Order.shop_id == Shop.id) & sa.or_(
        Order.status.in_(FULFILLMENT_STATES),
        sa.and_(Order.status == "AWAITING_PAYMENT", Order.payment_method == "CASH",
                principal.role == Role.CASHIER),
    )
    rows = db.execute(sa.select(Shop.event_position, Order).outerjoin(Order, join)
                      .where(Shop.id == principal.shop_id)
                      .order_by(Order.created_at, Order.id)).all()
    if not rows:
        raise HTTPException(404, "Shop not found")
    items = ticket_items(db, principal.shop_id, {order.id for _, order in rows if order is not None})
    orders, approvals = [], []
    for _, order in rows:
        if order is not None:
            destination = approvals if order.status == "AWAITING_PAYMENT" else orders
            destination.append({**order_data(order), "items": items.get(order.id, [])})
    return rows[0][0], {"orders": orders, "cash_approvals": approvals}


def order_snapshot(db: Session, stream: Stream) -> tuple[int, dict]:
    principal = stream.principal
    principal.require("orders.own")
    latest_qr = sa.select(CheckoutAttempt.id).where(
        CheckoutAttempt.shop_id == Order.shop_id, CheckoutAttempt.order_id == Order.id,
    ).order_by(CheckoutAttempt.created_at.desc(), CheckoutAttempt.id.desc()).limit(1).correlate(Order)
    row = db.execute(sa.select(Shop.event_position, Order, CheckoutAttempt)
        .join(Order, Order.shop_id == Shop.id)
        .outerjoin(CheckoutAttempt, CheckoutAttempt.id == latest_qr.scalar_subquery())
        .where(
            Shop.id == principal.shop_id, Order.id == stream.order_id,
            Order.customer_session_id == principal.session_id,
        )).one_or_none()
    if row is None:
        raise HTTPException(404, "Order not found")
    position, order, attempt = row
    return position, customer_status(order, attempt)


def snapshot_frame(stream: Stream, position: int, snapshot: dict) -> dict:
    return {
        "type": "stream.snapshot", "last_event_id": stream.cursor(position),
        "shop_id": stream.principal.shop_id, "order_id": stream.order_id, "data": snapshot,
    }


def checkpoint_frame(stream: Stream, position: int) -> dict:
    return {"type": "stream.checkpoint", "last_event_id": stream.cursor(position)}


def audience_filter(stream: Stream):
    fulfillment = CommerceEvent.event_type == "order.paid"
    status = CommerceEvent.event_type == "order.status_changed"
    if stream.order_id:
        return (CommerceEvent.order_id == stream.order_id) & (fulfillment | status)
    visible = fulfillment | (status & CommerceEvent.data["token_number"].as_integer().is_not(None))
    if stream.principal.role == Role.CASHIER:
        visible = visible | CommerceEvent.event_type.in_(CASHIER_EVENTS)
    return visible


def read_window(
    db: Session, stream: Stream, after: int, replay_end: int | None,
) -> tuple[int, list[dict]]:
    join = (
        (CommerceEvent.shop_id == Shop.id)
        & (CommerceEvent.position > after)
        & audience_filter(stream)
    )
    if replay_end is not None:
        join = join & (CommerceEvent.position <= replay_end)
    rows = db.execute(sa.select(Shop.event_position, CommerceEvent).outerjoin(CommerceEvent, join)
                      .where(Shop.id == stream.principal.shop_id)
                      .order_by(CommerceEvent.position).limit(BATCH_SIZE)).all()
    if not rows:
        raise HTTPException(404, "Shop not found")
    visible = [event for _, event in rows if event is not None]
    # Staff ticket lines are frozen at checkout. Load them for old and new outbox events alike.
    items = ticket_items(db, stream.principal.shop_id, {
        event.order_id for event in visible
        if stream.order_id is None and event.order_id and event.event_type in ORDER_EVENTS
    })
    head = rows[0][0] if replay_end is None else replay_end
    next_position = visible[-1].position if len(visible) == BATCH_SIZE else head
    return next_position, [
        {
            "type": event.event_type, "event_id": stream.cursor(event.position),
            "shop_id": event.shop_id, "order_id": event.order_id,
            "order_version": event.data.get("version"), "occurred_at": event.occurred_at.isoformat(),
            "replayed": replay_end is not None,
            "data": ({**event.data, "items": items.get(event.order_id, [])}
                     if stream.order_id is None and event.event_type in ORDER_EVENTS else event.data),
        }
        for event in visible
    ]
