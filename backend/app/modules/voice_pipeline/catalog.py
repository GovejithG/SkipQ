import re
import unicodedata
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models import MenuItem

from .schemas import Extraction, VoiceError


@dataclass(frozen=True)
class VoiceItem:
    id: str
    names: tuple[str, ...]
    aliases: tuple[str, ...]
    modifiers: tuple[str, ...]


def load_menu(db: Session, shop_id: str) -> list[VoiceItem]:
    return [
        VoiceItem(item.id, tuple(item.labels.values()), tuple(item.aliases), tuple(item.modifiers))
        for item in db.scalars(sa.select(MenuItem).where(
            MenuItem.shop_id == shop_id, MenuItem.active, MenuItem.in_stock,
        ).order_by(MenuItem.id))
    ]


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def keyterms(menu: list[VoiceItem]) -> list[str]:
    terms: dict[str, str] = {}
    for item in menu:
        for term in (*item.names, *item.aliases):
            name = term.strip()
            if 1 <= len(name) <= 64:
                terms.setdefault(normalize(name), name)
    return list(terms.values())[:50]


def matches(transcript: str, menu: list[VoiceItem]) -> list[tuple[int, int, set[str]]]:
    index: dict[str, set[str]] = {}
    for item in menu:
        for label in (*item.names, *item.aliases):
            term = normalize(label)
            if term:
                index.setdefault(term, set()).add(item.id)
    text = normalize(transcript)
    candidates = [
        (match.start(), match.end(), ids)
        for name, ids in index.items()
        for match in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text)
    ]
    selected: list[tuple[int, int, set[str]]] = []
    for start, end, ids in sorted(candidates, key=lambda span: (span[0], span[0] - span[1])):
        if not selected or start >= selected[-1][1]:
            selected.append((start, end, ids))
    return selected


def validate_items(extraction: Extraction, menu: list[VoiceItem]) -> None:
    eligible = {item.id: item for item in menu}
    for line in extraction.items:
        item = eligible.get(line.item_id)
        if item is None or len(set(line.modifiers)) != len(line.modifiers):
            raise VoiceError(422, "VOICE_UNGROUNDED", "Please choose available items from the menu.")
        if set(line.modifiers) - set(item.modifiers):
            raise VoiceError(422, "VOICE_UNGROUNDED", "Please choose available item options.")
