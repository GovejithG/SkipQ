import asyncio
from contextlib import suppress
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.models import Order
from app.modules.auth_rbac.dependencies import Database, customer_by_cookie, require_browser_proof, staff_principal
from app.modules.auth_rbac.pos import Staff
from app.modules.auth_rbac.schemas import AuthInput
from app.modules.auth_rbac.security import CUSTOMER_COOKIE, Principal, Role, audit, invalid_credentials, rate_limit
from app.modules.order_pricing_engine.pricing import Version
from app.modules.order_pricing_engine.transactions import event, lock_shop
from app.modules.payment_webhooks.settlement import order_data

from .streams import (
    REPLAY_WINDOW, Stream, checkpoint_frame, order_snapshot, queue_snapshot,
    read_window, snapshot_frame,
)

router = APIRouter(tags=["kitchen and realtime"])
POLL_SECONDS = 0.45
SEND_DEADLINE = 5
NEXT_STAGE = {"PAID": "PREPARING", "PREPARING": "READY", "READY": "COMPLETED"}
CLOSE_CODES = {400: 4400, 401: 4401, 403: 4403, 404: 4404, 429: 4429}


class StageInput(AuthInput):
    status: Literal["PREPARING", "READY", "COMPLETED"]
    version: Version


@router.get("/api/pos/queue")
def pos_queue(request: Request, principal: Staff, db: Database):
    position, snapshot = queue_snapshot(db, principal)
    stream = Stream(principal, request.app.state.settings)
    return {**snapshot, "last_event_id": stream.cursor(position)}


@router.patch("/api/pos/orders/{order_id}/status", dependencies=[Depends(require_browser_proof)])
def advance_order(order_id: str, body: StageInput, request: Request, principal: Staff, db: Database):
    principal.require("orders.fulfill")
    shop = lock_shop(db, principal.shop_id)
    order = db.scalar(sa.select(Order).where(Order.id == order_id, Order.shop_id == shop.id))
    if order is None:
        raise HTTPException(404, "Order not found")
    if order.status == body.status and order.version == body.version + 1:
        return order_data(order)
    if order.version != body.version or NEXT_STAGE.get(order.status) != body.status:
        raise HTTPException(409, "Order version or fulfillment transition is invalid")
    previous = order.status
    order.status = body.status
    order.version += 1
    updated = order_data(order)
    event(db, shop, "order.status_changed", updated, order_id=order.id)
    audit(db, request, shop.id, "ORDER_FULFILLMENT_UPDATED", "order", order.id,
          actor_user_id=principal.user_id, after={"from": previous, "to": order.status})
    db.commit()
    return updated


def socket_principal(websocket: WebSocket, db: Session, order_id: str | None) -> Principal:
    if order_id is None:
        return staff_principal(websocket, db)
    session = customer_by_cookie(db, websocket.cookies.get(CUSTOMER_COOKIE), touch=False)
    if session is None:
        raise invalid_credentials()
    return Principal(Role.CUSTOMER, session.shop_id, session.id)


def initialize(websocket: WebSocket, order_id: str | None):
    with websocket.app.state.session_factory() as db:
        rate_limit(db, websocket, "realtime-upgrade", 180)
        principal = socket_principal(websocket, db, order_id)
        stream = Stream(principal, websocket.app.state.settings, order_id)
        watermark, snapshot = order_snapshot(db, stream) if order_id else queue_snapshot(db, principal)
        cursor = websocket.query_params.get("last_event_id")
        if cursor is not None:
            after = stream.position(cursor)
            if after > watermark:
                raise HTTPException(400, "Invalid stream cursor")
            if after >= max(0, watermark - REPLAY_WINDOW):
                return stream, after, watermark, None
        return stream, watermark, watermark, snapshot_frame(stream, watermark, snapshot)


def batch(websocket: WebSocket, stream: Stream, after: int, watermark: int | None):
    with websocket.app.state.session_factory() as db:
        current = socket_principal(websocket, db, stream.order_id)
        if current != stream.principal:
            raise invalid_credentials()
        if stream.order_id and not db.scalar(sa.select(Order.id).where(
            Order.id == stream.order_id, Order.shop_id == current.shop_id,
            Order.customer_session_id == current.session_id,
        )):
            raise HTTPException(404, "Order not found")
        return read_window(db, stream, after, watermark)


async def send_frames(websocket: WebSocket, frames: list[dict]) -> None:
    async with asyncio.timeout(SEND_DEADLINE):
        for frame in frames:
            await websocket.send_json(frame)


async def serve(websocket: WebSocket, order_id: str | None):
    if websocket.headers.get("origin") not in websocket.app.state.allowed_origins:
        await websocket.close(code=4403)
        return

    receiver = None
    try:
        stream, position, watermark, snapshot = await run_in_threadpool(initialize, websocket, order_id)
        await websocket.accept()
        receiver = asyncio.create_task(websocket.receive())
        if snapshot is not None:
            await send_frames(websocket, [snapshot])
        else:
            while position < watermark:
                if receiver.done():
                    break
                position, events = await run_in_threadpool(batch, websocket, stream, position, watermark)
                if not receiver.done():
                    await send_frames(websocket, events)
            if not receiver.done():
                await send_frames(websocket, [checkpoint_frame(stream, watermark)])

        while not receiver.done():
            before = position
            position, events = await run_in_threadpool(batch, websocket, stream, position, None)
            if not receiver.done():
                await send_frames(websocket, events)
            if before == position or not events:
                await asyncio.wait((receiver,), timeout=POLL_SECONDS)
        if receiver.result()["type"] != "websocket.disconnect":
            await websocket.close(code=1008)
    except HTTPException as error:
        with suppress(RuntimeError, OSError):
            if error.status_code == 400 and receiver is None:
                # The room has been authorized. Let browser clients distinguish bad cursors.
                await websocket.accept()
            await websocket.close(code=CLOSE_CODES.get(error.status_code, 1011))
    except (WebSocketDisconnect, OSError):
        pass
    except (TimeoutError, SQLAlchemyError):
        with suppress(RuntimeError, OSError):
            await websocket.close(code=1011)
    finally:
        if receiver is not None and not receiver.done():
            receiver.cancel()
            with suppress(asyncio.CancelledError):
                await receiver


@router.websocket("/ws/pos/queue")
async def staff_stream(websocket: WebSocket):
    await serve(websocket, None)


@router.websocket("/ws/order/{order_id}")
async def customer_stream(websocket: WebSocket, order_id: str):
    await serve(websocket, order_id)
