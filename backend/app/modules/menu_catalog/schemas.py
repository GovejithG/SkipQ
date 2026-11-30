from typing import Annotated

from fastapi import HTTPException
from pydantic import Field, StringConstraints, ValidationError, field_validator

from app.modules.auth_rbac.schemas import AuthInput

Label = Annotated[str, Field(min_length=1, max_length=160)]
Term = Annotated[str, Field(min_length=1, max_length=128)]
Money = Annotated[int, Field(ge=0, le=1_000_000)]
CategoryId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,8}$")]


class CategoryInput(AuthInput):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class MenuInput(AuthInput):
    labels: Annotated[dict[str, Label], Field(min_length=1, max_length=20)]
    category: CategoryId = "other"
    aliases: Annotated[list[Term], Field(max_length=50)] = Field(default_factory=list)
    modifiers: Annotated[list[Term], Field(max_length=30)] = Field(default_factory=list)
    unit_price_paise: Money
    parcel_price_paise: Money = 0
    tax_bps: Annotated[int, Field(ge=0, le=10000)] = 0
    active: bool = True
    in_stock: bool = True

    @field_validator("labels")
    @classmethod
    def label_size(cls, value):
        if any(not key or len(key) > 32 or not label.strip() for key, label in value.items()):
            raise ValueError("Invalid label")
        return value

    @field_validator("aliases", "modifiers")
    @classmethod
    def distinct_terms(cls, value: list[str]) -> list[str]:
        terms = [term.strip() for term in value]
        if any(not term for term in terms) or len({term.casefold() for term in terms}) != len(terms):
            raise ValueError("Terms must be nonempty and distinct")
        return terms

    @classmethod
    def validate_patch(cls, current: dict, changes: dict):
        allowed = set(cls.model_fields)
        if not changes or set(changes) - allowed:
            raise HTTPException(422, "Invalid menu edit")
        try:
            fields = {key: current[key] for key in allowed}
            return cls.model_validate({**fields, **changes})
        except ValidationError as error:
            raise HTTPException(422, "Invalid menu edit") from error


class StockInput(AuthInput):
    in_stock: bool
