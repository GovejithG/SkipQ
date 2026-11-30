STARTER_CATEGORIES = (("tea", "Teas"), ("snack", "Snacks"))
STARTER_MENU = (
    ("sulaimani", "Sulaimani", "tea", 1500, ()),
    ("ginger-tea", "Ginger Tea", "tea", 2000, ("adrak chai", "inji chaya", "shunti tea")),
    ("cutting-chai", "Cutting Chai", "tea", 1500, ()),
    ("egg-puff", "Egg Puff", "snack", 2500, ()),
    ("samosa", "Samosa", "snack", 2000, ()),
    ("pazham-pori", "Pazham Pori", "snack", 2000, ()),
)


def starter_categories(shop_id: str):
    for position, (key, name) in enumerate(STARTER_CATEGORIES):
        yield {"shop_id": shop_id, "id": key, "name": name, "name_key": name.casefold(), "position": position}


def starter_items(shop_id: str):
    for slug, name, category, price, aliases in STARTER_MENU:
        yield slug, {
            "shop_id": shop_id,
            "labels": {"en-IN": name},
            "category": category,
            "aliases": list(aliases),
            "unit_price_paise": price,
        }
