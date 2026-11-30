from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.db import utc_now
from app.main import create_app
from app.models import DeviceSession
from app.modules.auth_rbac.security import CUSTOMER_COOKIE, DEVICE_COOKIE, digest
from app.modules.kds_realtime import routes
from app.modules.order_pricing_engine.models import CommerceEvent

from test_auth import BASE, BROWSER, OTHER, SHOP, client, context, enroll, owner_headers  # noqa: F401
from test_commerce import after_checkout, draft, prepare_shop, start_checkout

STAFF_SOCKET = "/ws/pos/queue"


def socket_url(path, cursor=None):
    tail = "?last_event_id=" + cursor if cursor else ""
    return "wss://api.skipq.test" + path + tail


def cookie_header(browser, *names):
    return {"Cookie": "; ".join(f"{name}={browser.cookies[name]}" for name in names)}


def approve(browser, awaiting, key="kds-approve"):
    result = after_checkout(browser, awaiting["order_id"], "cash-approval", {
        "version": awaiting["version"], "amount_paise": awaiting["total_paise"],
    }, key)
    assert result.status_code == 200, result.text
    return result.json()


def stage(browser, order, target):
    return browser.patch(f"/api/pos/orders/{order['order_id']}/status", json={
        "status": target, "version": order["version"],
    })


def test_paid_outbox_delivers_to_cashier_and_own_order(client, context):
    owner, item = prepare_shop(client)
    order = draft(client, item)
    ticket = [{"item_label": "Tea", "quantity": 1, "modifiers": ["no sugar"], "takeaway": True}]
    customer_path = f"/ws/order/{order['order_id']}"
    with client.websocket_connect(socket_url(STAFF_SOCKET)) as staff:
        snapshot = staff.receive_json()
        assert snapshot["data"] == {"orders": [], "cash_approvals": []}
        assert snapshot["last_event_id"] == client.get("/api/pos/queue").json()["last_event_id"]
        with client.websocket_connect(socket_url(customer_path)) as customer:
            assert customer.receive_json()["data"]["status"] == "DRAFT"
            awaiting = start_checkout(client, order, "CASH").json()
            approval = staff.receive_json()
            assert approval["type"] == "cash_approval.requested"
            assert approval["data"]["token_number"] is None
            assert approval["data"]["items"] == ticket
            assert client.get("/api/pos/queue").json()["orders"] == []
            paid = approve(client, awaiting)
            staff_event = staff.receive_json()
            customer_event = customer.receive_json()
            for event in (staff_event, customer_event):
                assert event["type"] == "order.paid" and not event["replayed"]
                assert event["data"]["token_number"] == paid["token_number"] == 1
                assert event["order_version"] == paid["version"]
            assert staff_event["event_id"] != customer_event["event_id"]
            assert staff_event["data"]["items"] == ticket
            assert "items" not in customer_event["data"]
    assert client.patch(f"/api/admin/menu/{item}", headers=owner, json={
        "labels": {"en-IN": "Renamed tea"},
    }).status_code == 200
    assert client.get("/api/pos/queue").json()["orders"][0]["items"] == ticket
    with client.websocket_connect(socket_url(STAFF_SOCKET, snapshot["last_event_id"])) as replay:
        assert replay.receive_json()["data"]["items"] == ticket
        assert replay.receive_json()["data"]["items"] == ticket
    with context[1].connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(CommerceEvent)
                           .where(CommerceEvent.event_type == "order.paid")) == 1


def test_kitchen_transitions_replay_and_live_handoff_across_instances(client, context):
    _, item = prepare_shop(client)
    order = draft(client, item)
    customer_path = f"/ws/order/{order['order_id']}"
    with client.websocket_connect(socket_url(customer_path)) as customer:
        cursor = customer.receive_json()["last_event_id"]

    paid = approve(client, start_checkout(client, order, "CASH").json())
    assert stage(client, paid, "PREPARING").status_code == 403
    await_other = start_checkout(client, draft(client, item), "CASH", key="another-order").json()
    with TestClient(create_app(context[0]), base_url=BASE, headers=BROWSER) as kitchen:
        owner = owner_headers(kitchen)
        staff_id, _ = enroll(kitchen, owner, role="KITCHEN")
        assert kitchen.post("/api/pos/auth/login", json={
            "shop_id": SHOP, "staff_id": staff_id, "pin": "2846",
        }).status_code == 200
        assert stage(kitchen, paid, "READY").status_code == 409
        assert stage(kitchen, await_other, "PREPARING").status_code == 409
        with kitchen.websocket_connect(socket_url(STAFF_SOCKET)) as kds:
            snapshot = kds.receive_json()
            assert snapshot["data"]["cash_approvals"] == []
            assert snapshot["data"]["orders"][0]["order_id"] == order["order_id"]

            preparing = stage(kitchen, paid, "PREPARING")
            assert preparing.status_code == 200, preparing.text
            preparing_event = kds.receive_json()
            assert preparing_event["data"]["status"] == "PREPARING"
            assert preparing_event["data"]["items"] == snapshot["data"]["orders"][0]["items"]
            assert stage(kitchen, paid, "PREPARING").json() == preparing.json()

            # The reconnect is served by a second app instance over the same outbox.
            customer_cookie = cookie_header(client, CUSTOMER_COOKIE)
            with kitchen.websocket_connect(socket_url(customer_path, cursor), headers=customer_cookie) as reconnect:
                replay_paid, replay_preparing = reconnect.receive_json(), reconnect.receive_json()
                assert [message["data"]["status"] for message in (replay_paid, replay_preparing)] == ["PAID", "PREPARING"]
                assert replay_paid["replayed"] and replay_preparing["replayed"]
                assert reconnect.receive_json()["type"] == "stream.checkpoint"

                ready = stage(kitchen, preparing.json(), "READY")
                assert ready.status_code == 200, ready.text
                live = reconnect.receive_json()
                assert live["data"]["status"] == "READY" and not live["replayed"]
                assert kds.receive_json()["data"]["status"] == "READY"
                assert stage(kitchen, ready.json(), "COMPLETED").json()["status"] == "COMPLETED"
                assert reconnect.receive_json()["data"]["status"] == "COMPLETED"
                assert kds.receive_json()["data"]["status"] == "COMPLETED"
    assert client.get("/api/pos/queue").json()["orders"] == []


def test_socket_origin_and_customer_cursor_are_scoped(client, context):
    _, item = prepare_shop(client)
    first, second = draft(client, item), draft(client, item)
    path = f"/ws/order/{first['order_id']}"
    with pytest.raises(WebSocketDisconnect) as bad_origin:
        with client.websocket_connect(socket_url(path), headers={"Origin": "https://elsewhere.test"}):
            pass
    assert bad_origin.value.code == 4403

    with client.websocket_connect(socket_url(path)) as first_stream:
        cursor = first_stream.receive_json()["last_event_id"]
    with client.websocket_connect(socket_url(f"/ws/order/{second['order_id']}", cursor)) as wrong_order:
        with pytest.raises(WebSocketDisconnect) as rejected:
            wrong_order.receive_json()
        assert rejected.value.code == 4400

    with TestClient(create_app(context[0]), base_url=BASE, headers=BROWSER) as outsider:
        other_owner = owner_headers(outsider, OTHER)
        staff_id, _ = enroll(outsider, other_owner, shop=OTHER)
        assert outsider.post("/api/pos/auth/login", json={
            "shop_id": OTHER, "staff_id": staff_id, "pin": "2846",
        }).status_code == 200
        issued = outsider.post("/api/admin/customer-qr", headers=other_owner, json={}).json()
        query = parse_qs(urlsplit(issued["url"]).query)
        assert outsider.post("/api/order/session", json={
            "shop_id": OTHER, "exp": issued["exp"], "sig": query["sig"][0],
        }).status_code == 200
        with pytest.raises(WebSocketDisconnect) as unauthorized:
            with outsider.websocket_connect(socket_url(path)):
                pass
        assert unauthorized.value.code == 4404
        menu_item = outsider.post("/api/admin/menu", headers=other_owner, json={
            "labels": {"en-IN": "Other Tea"}, "unit_price_paise": 500,
        }).json()["item_id"]
        with outsider.websocket_connect(socket_url(STAFF_SOCKET)) as other_stream:
            assert other_stream.receive_json()["shop_id"] == OTHER
            assert client.patch(f"/api/pos/menu/{item}/stock", json={"in_stock": False}).status_code == 200
            assert outsider.patch(f"/api/pos/menu/{menu_item}/stock", json={"in_stock": False}).status_code == 200
            update = other_stream.receive_json()
            assert update["shop_id"] == OTHER and update["data"]["item_id"] == menu_item


def test_stale_cursor_gets_a_fresh_snapshot_and_streams_new_work(client, monkeypatch):
    _, item = prepare_shop(client)
    with client.websocket_connect(socket_url(STAFF_SOCKET)) as staff:
        cursor = staff.receive_json()["last_event_id"]
    monkeypatch.setattr(routes, "REPLAY_WINDOW", 1)
    awaiting = start_checkout(client, draft(client, item), "CASH").json()
    approve(client, awaiting)
    with client.websocket_connect(socket_url(STAFF_SOCKET, cursor)) as reconnect:
        fresh = reconnect.receive_json()
        assert fresh["type"] == "stream.snapshot"
        assert fresh["last_event_id"] != cursor
        assert fresh["data"]["orders"][0]["status"] == "PAID"
        assert client.patch(f"/api/pos/menu/{item}/stock", json={"in_stock": False}).status_code == 200
        assert reconnect.receive_json()["type"] == "menu.stock_changed"


def test_revoked_device_and_expired_customer_close_active_sockets(client, context):
    owner, item = prepare_shop(client)
    order = draft(client, item)
    customer_path = f"/ws/order/{order['order_id']}"
    with client.websocket_connect(socket_url(STAFF_SOCKET)) as staff:
        assert staff.receive_json()["type"] == "stream.snapshot"
        with client.websocket_connect(socket_url(customer_path)) as customer:
            assert customer.receive_json()["type"] == "stream.snapshot"
            _, engine = context
            with engine.begin() as conn:
                device_id = conn.scalar(sa.select(DeviceSession.id).where(
                    DeviceSession.credential_digest == digest(client.cookies[DEVICE_COOKIE]),
                ))
                conn.execute(sa.update(DeviceSession).where(
                    DeviceSession.credential_digest == digest(client.cookies[CUSTOMER_COOKIE]),
                ).values(expires_at=utc_now() - timedelta(seconds=1)))
            assert client.delete(f"/api/admin/devices/{device_id}", headers=owner).status_code == 204
            for socket in (staff, customer):
                with pytest.raises(WebSocketDisconnect) as closed:
                    socket.receive_json()
                assert closed.value.code == 4401
