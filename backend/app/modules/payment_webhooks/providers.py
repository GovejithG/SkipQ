import base64
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
import qrcode
from qrcode.image.svg import SvgPathImage

from app.config import Settings
from app.models import Shop
from app.modules.auth_rbac.admin import decrypt_gateway_credentials
from app.modules.auth_rbac.schemas import GatewaySettings
from app.modules.auth_rbac.security import keyed_digest


class GatewayError(Exception):
    pass


@dataclass(frozen=True)
class QR:
    id: str
    display_url: str
    expires_at: datetime


@dataclass(frozen=True)
class Refund:
    id: str
    status: str


class MockGateway:
    name = "mock"

    def __init__(self, shop: Shop, settings: Settings):
        self.account_id = f"mock_{shop.id}"
        self.secret = keyed_digest(settings, "mock-payment-webhook", shop.id)

    def upi_available(self) -> bool:
        return True

    def create_qr(self, attempt_id: str, amount: int, deadline: datetime) -> QR:
        qr_id = f"mock_qr_{attempt_id}"
        image = qrcode.make(f"skipq-mock:{qr_id}:{amount}", image_factory=SvgPathImage)
        image_bytes = image.to_string()
        display = "data:image/svg+xml;base64," + base64.b64encode(image_bytes).decode()
        return QR(qr_id, display, deadline)

    def credited(self, _qr_id: str) -> bool:
        return False

    def close_qr(self, _qr_id: str) -> None:
        return None

    def refund(
        self, _payment_id: str, _amount: int, ref: str, provider_refund_id: str | None,
    ) -> Refund:
        return Refund(provider_refund_id or f"mock_refund_{ref}", "processed")


class RazorpayGateway:
    name = "razorpay"

    def __init__(self, credentials: GatewaySettings):
        if not credentials.account_id or not re.fullmatch(r"acc_[a-zA-Z0-9]+", credentials.account_id):
            raise GatewayError("Razorpay account ID is required")
        self.account_id = credentials.account_id
        self.secret = credentials.webhook_secret
        self.auth = (credentials.key_id, credentials.key_secret)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = httpx.request(
                method, f"https://api.razorpay.com/v1/{path}", auth=self.auth,
                timeout=httpx.Timeout(4.0, connect=2.0), follow_redirects=False, **kwargs,
            )
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict):
                return data
        except (httpx.HTTPError, ValueError) as error:
            # Avoid exposing credentials and provider response bodies.
            raise GatewayError("Razorpay request failed") from error
        raise GatewayError("Invalid Razorpay response")

    def upi_available(self) -> bool:
        data = self._request("GET", "payments/downtimes")
        items = data.get("items")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise GatewayError("Invalid downtime response")
        return not any(item.get("method") == "upi" and item.get("status") != "resolved" for item in items)

    def create_qr(self, attempt_id: str, amount: int, deadline: datetime) -> QR:
        data = self._request("POST", "payments/qr_codes", json={
            "type": "upi_qr", "usage": "single_use", "fixed_amount": True,
            "payment_amount": amount, "close_by": int(deadline.timestamp()),
            "name": "SkipQ checkout", "notes": {"skipq_checkout": attempt_id},
        })
        try:
            display_url = data["image_url"]
            qr_id = data["id"]
            expiry = datetime.fromtimestamp(int(data["close_by"]), UTC)
            address = urlsplit(display_url)
            if (
                not re.fullmatch(r"qr_[a-zA-Z0-9]+", qr_id)
                or data["payment_amount"] != amount
                or address.scheme != "https" or not address.hostname
                or data["usage"] != "single_use" or data["fixed_amount"] is not True
            ):
                raise ValueError
            return QR(qr_id, display_url, expiry)
        except (KeyError, ValueError, TypeError, OverflowError, OSError) as error:
            raise GatewayError("Invalid QR response") from error

    def credited(self, qr_id: str) -> bool:
        data = self._request("GET", f"payments/qr_codes/{qr_id}")
        if data.get("id") != qr_id or type(data.get("payments_count_received")) is not int:
            raise GatewayError("Invalid QR status response")
        return data["payments_count_received"] > 0

    def close_qr(self, qr_id: str) -> None:
        data = self._request("GET", f"payments/qr_codes/{qr_id}")
        if data.get("status") != "closed":
            self._request("POST", f"payments/qr_codes/{qr_id}/close")

    def refund(
        self, payment_id: str, amount: int, ref: str, provider_refund_id: str | None,
    ) -> Refund:
        path = f"payments/{payment_id}/refund"
        if provider_refund_id:
            data = self._request("GET", f"{path}s/{provider_refund_id}")
        else:
            data = self._request(
                "POST", path, json={"amount": amount}, headers={"X-Refund-Idempotency": ref},
            )
        refund_id, status = data.get("id"), data.get("status")
        if not (
            isinstance(refund_id, str) and re.fullmatch(r"rfnd_[a-zA-Z0-9]+", refund_id)
            and data.get("payment_id") == payment_id and data.get("amount") == amount
            and (provider_refund_id is None or provider_refund_id == refund_id)
            and status in {"pending", "processed", "failed"}
        ):
            raise GatewayError("Invalid refund response")
        return Refund(refund_id, status)


def gateway_for(shop: Shop, settings: Settings, mode: str | None = None) -> MockGateway | RazorpayGateway:
    mode = mode or settings.payment_provider
    if mode == "mock":
        return MockGateway(shop, settings)
    credentials = decrypt_gateway_credentials(shop, settings)
    if credentials is None:
        raise GatewayError("Razorpay credentials are unavailable")
    return RazorpayGateway(credentials)


def signature(secret: str, body: bytes) -> str:
    return hmac.digest(secret.encode(), body, "sha256").hex()
