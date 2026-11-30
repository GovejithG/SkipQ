from dataclasses import dataclass
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import Field
from sqlalchemy.orm import Session

from app.models import MenuItem, Order, OrderItem
from app.modules.auth_rbac.schemas import AuthInput, Identifier

Paise = Annotated[int, Field(ge=0, le=2_147_483_647)]
Version = Annotated[int, Field(ge=1, le=2_147_483_647)]


class LineInput(AuthInput):
    item_id: Identifier
    quantity: Annotated[int, Field(ge=1, le=100)]
    modifiers: Annotated[list[str], Field(max_length=30)] = Field(default_factory=list)
    takeaway: bool = False


class DraftInput(AuthInput):
    items: Annotated[list[LineInput], Field(min_length=1, max_length=50)]
    voice_request_id: Identifier | None = None


class DraftEdit(DraftInput):
    version: Version


class CheckoutInput(AuthInput):
    method: Literal["UPI", "CASH"]
    version: Version


class CashInput(AuthInput):
    version: Version
    amount_paise: Paise


class CancelCashInput(AuthInput):
    version: Version


class VoidInput(AuthInput):
    version: Version
    reason: Annotated[str, Field(min_length=1, max_length=160)]


@dataclass(frozen=True)
class Quote:
    lines: list[dict]
    subtotal: int
    parcel: int
    tax: int
    total: int
    flagged: bool


def price_order(db: Session, shop_id: str, lines: list[LineInput]) -> Quote:
    catalog = {item.id: item for item in db.scalars(sa.select(MenuItem).where(
        MenuItem.shop_id == shop_id, MenuItem.active, MenuItem.in_stock,
        MenuItem.id.in_({line.item_id for line in lines}),
    ))}
    snapshots = []
    subtotal = parcel = tax = quantity = 0
    for line in lines:
        item = catalog.get(line.item_id)
        if item is None:
            raise HTTPException(409, "A menu item is unavailable")
        if len(set(line.modifiers)) != len(line.modifiers) or set(line.modifiers) - set(item.modifiers):
            raise HTTPException(422, "An item has invalid modifiers")
        base = item.unit_price_paise * line.quantity
        packaging = item.parcel_price_paise * line.quantity if line.takeaway else 0
        line_tax = ((base + packaging) * item.tax_bps + 5000) // 10000
        snapshots.append({
            "menu_item_id": item.id, "item_label": item.labels.get("en-IN") or next(iter(item.labels.values())),
            "quantity": line.quantity, "modifiers": sorted(line.modifiers), "takeaway": line.takeaway,
            "unit_price_paise": item.unit_price_paise, "parcel_paise": packaging,
            "tax_paise": line_tax, "line_total_paise": base + packaging + line_tax,
        })
        subtotal += base
        parcel += packaging
        tax += line_tax
        quantity += line.quantity
    total = subtotal + parcel + tax
    if total > 2_147_483_647:
        raise HTTPException(422, "Order total exceeds the supported range")
    return Quote(snapshots, subtotal, parcel, tax, total, quantity > 15 or total > 200_000)


def save_quote(db: Session, order: Order, shop_revision: int, quote: Quote) -> None:
    order.quote_revision = shop_revision
    order.subtotal_paise, order.parcel_paise = quote.subtotal, quote.parcel
    order.tax_paise, order.total_paise, order.sanity_flag = quote.tax, quote.total, quote.flagged
    db.flush()
    db.execute(sa.delete(OrderItem).where(
        OrderItem.shop_id == order.shop_id, OrderItem.order_id == order.id,
    ))
    db.add_all(OrderItem(shop_id=order.shop_id, order_id=order.id, **line) for line in quote.lines)


def checkout_quote(db: Session, order: Order, shop_revision: int) -> None:
    items = list(db.scalars(sa.select(OrderItem).where(
        OrderItem.shop_id == order.shop_id, OrderItem.order_id == order.id,
    )))
    if not items:
        raise HTTPException(409, "The order has no items")
    quote = price_order(db, order.shop_id, [
        LineInput(item_id=i.menu_item_id, quantity=i.quantity, modifiers=i.modifiers, takeaway=i.takeaway)
        for i in items
    ])
    price_keys = ("unit_price_paise", "parcel_paise", "tax_paise", "line_total_paise")
    if order.total_paise != quote.total or any(
        any(getattr(item, key) != line[key] for key in price_keys)
        for item, line in zip(items, quote.lines, strict=True)
    ):
        raise HTTPException(409, "Menu pricing changed. Update the draft before checkout.")
    if quote.total <= 0:
        raise HTTPException(422, "Checkout requires a positive total")
    order.quote_revision = shop_revision
