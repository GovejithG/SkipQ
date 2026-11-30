from secrets import token_urlsafe

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.models import MenuCategory, MenuItem, Shop
from app.modules.auth_rbac.dependencies import Database, require_browser_proof
from app.modules.auth_rbac.admin import Owner
from app.modules.auth_rbac.customer import Customer
from app.modules.auth_rbac.pos import Staff
from app.modules.auth_rbac.security import audit
from app.modules.order_pricing_engine.transactions import event, lock_shop

from .schemas import CategoryInput, MenuInput, StockInput

router = APIRouter(tags=["menu catalog"])
browser = [Depends(require_browser_proof)]


def menu_data(item: MenuItem) -> dict:
    return {
        "item_id": item.id, "labels": item.labels, "category": item.category, "aliases": item.aliases,
        "modifiers": item.modifiers, "unit_price_paise": item.unit_price_paise,
        "parcel_price_paise": item.parcel_price_paise, "tax_bps": item.tax_bps,
        "active": item.active, "in_stock": item.in_stock,
    }


def scoped_item(db: Database, shop_id: str, item_id: str) -> MenuItem:
    item = db.scalar(sa.select(MenuItem).where(MenuItem.shop_id == shop_id, MenuItem.id == item_id))
    if item is None:
        raise HTTPException(404, "Menu item not found")
    return item


def require_category(db: Database, shop_id: str, category: str) -> None:
    if category != "other" and db.get(MenuCategory, (shop_id, category)) is None:
        raise HTTPException(422, "Choose a category from this shop.")


def _catalog(db: Database, shop_id: str, include_inactive: bool = False) -> dict:
    join = MenuItem.shop_id == Shop.id
    if not include_inactive:
        join = join & MenuItem.active
    rows = db.execute(sa.select(Shop.catalog_revision, Shop.name, MenuItem).outerjoin(MenuItem, join)
                      .where(Shop.id == shop_id).order_by(MenuItem.id)).all()
    categories = db.scalars(sa.select(MenuCategory).where(MenuCategory.shop_id == shop_id)
                            .order_by(MenuCategory.position, MenuCategory.id))
    return {
        "catalog_revision": rows[0][0] if rows else None,
        "shop_name": rows[0][1] if rows else None,
        "items": [menu_data(item) for _, _, item in rows if item is not None],
        "categories": [{"id": category.id, "name": category.name} for category in categories],
    }


@router.get("/api/admin/menu")
def admin_menu(principal: Owner, db: Database):
    principal.require("menu.manage")
    return _catalog(db, principal.shop_id, True)


@router.post("/api/admin/menu/categories", status_code=201, dependencies=browser)
def create_category(body: CategoryInput, request: Request, principal: Owner, db: Database):
    principal.require("menu.manage")
    shop = lock_shop(db, principal.shop_id)
    name_key = body.name.casefold()
    existing = db.scalars(sa.select(MenuCategory).where(MenuCategory.shop_id == shop.id)).all()
    if any(category.name_key == name_key for category in existing):
        raise HTTPException(409, "This shop already has a category with that name.")
    used_ids = {category.id for category in existing}
    category_id = token_urlsafe(6)
    while category_id in used_ids:
        category_id = token_urlsafe(6)
    position = max((category.position for category in existing), default=-1) + 1
    db.add(MenuCategory(shop_id=shop.id, id=category_id, name=body.name, name_key=name_key, position=position))
    shop.catalog_revision += 1
    audit(db, request, shop.id, "MENU_CATEGORY_CREATED", "menu_category", category_id,
          actor_user_id=principal.user_id)
    db.commit()
    return {"id": category_id, "name": body.name}


@router.post("/api/admin/menu", status_code=201, dependencies=browser)
def create_item(body: MenuInput, request: Request, principal: Owner, db: Database):
    principal.require("menu.manage")
    shop = lock_shop(db, principal.shop_id)
    require_category(db, shop.id, body.category)
    shop.catalog_revision += 1
    item = MenuItem(shop_id=shop.id, catalog_revision=shop.catalog_revision, **body.model_dump())
    db.add(item)
    db.flush()
    audit(db, request, shop.id, "MENU_ITEM_CREATED", "menu_item", item.id,
          actor_user_id=principal.user_id)
    db.commit()
    return menu_data(item)


@router.patch("/api/admin/menu/{item_id}", dependencies=browser)
def edit_item(item_id: str, body: dict, request: Request, principal: Owner, db: Database):
    principal.require("menu.manage")
    shop = lock_shop(db, principal.shop_id)
    item = scoped_item(db, shop.id, item_id)
    current = menu_data(item)
    changes = MenuInput.validate_patch(current, body)
    require_category(db, shop.id, changes.category)
    previous = {key: current[key] for key in ("unit_price_paise", "parcel_price_paise", "tax_bps")}
    for key, value in changes.model_dump().items():
        setattr(item, key, value)
    next_prices = {key: getattr(item, key) for key in previous}
    shop.catalog_revision += 1
    item.catalog_revision = shop.catalog_revision
    action = "MENU_PRICE_UPDATED" if previous != next_prices else "MENU_ITEM_UPDATED"
    audit(db, request, shop.id, action, "menu_item", item.id, actor_user_id=principal.user_id,
          after={"previous": previous, "current": next_prices} if action == "MENU_PRICE_UPDATED" else None)
    db.commit()
    return menu_data(item)


@router.delete("/api/admin/menu/{item_id}", status_code=204, dependencies=browser)
def archive_item(item_id: str, request: Request, principal: Owner, db: Database):
    principal.require("menu.manage")
    shop = lock_shop(db, principal.shop_id)
    item = scoped_item(db, shop.id, item_id)
    if item.active:
        shop.catalog_revision += 1
        item.catalog_revision = shop.catalog_revision
        item.active = False
        audit(db, request, shop.id, "MENU_ITEM_ARCHIVED", "menu_item", item.id,
              actor_user_id=principal.user_id)
        db.commit()


@router.get("/api/pos/menu")
def pos_menu(principal: Staff, db: Database):
    principal.require("menu.pos.read")
    return _catalog(db, principal.shop_id)


@router.patch("/api/pos/menu/{item_id}/stock", dependencies=browser)
def toggle_stock(item_id: str, body: StockInput, principal: Staff, db: Database):
    principal.require("menu.stock")
    shop = lock_shop(db, principal.shop_id)
    item = scoped_item(db, shop.id, item_id)
    if not item.active:
        raise HTTPException(404, "Menu item not found")
    if item.in_stock != body.in_stock:
        item.in_stock = body.in_stock
        shop.catalog_revision += 1
        item.catalog_revision = shop.catalog_revision
        event(db, shop, "menu.stock_changed", {
            "item_id": item.id, "in_stock": item.in_stock, "catalog_revision": shop.catalog_revision,
        })
    db.commit()
    return {"item_id": item.id, "in_stock": item.in_stock, "catalog_revision": shop.catalog_revision}


@router.get("/api/order/menu")
def public_menu(request: Request, response: Response, principal: Customer, db: Database):
    principal.require("menu.public.read")
    catalog = _catalog(db, principal.shop_id)
    response.headers["ETag"] = f'"{principal.shop_id}:{catalog["catalog_revision"]}"'
    if request.headers.get("if-none-match") == response.headers["ETag"]:
        response.status_code = 304
        return None
    return catalog
