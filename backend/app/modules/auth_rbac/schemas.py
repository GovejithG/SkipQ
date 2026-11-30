import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Identifier = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")]
Password = Annotated[str, Field(min_length=1, max_length=128)]
Code = Annotated[str, Field(pattern=r"^[0-9]{6}$")]
Pin = Annotated[str, Field(pattern=r"^[0-9]{4,6}$")]


def normalize_login(value: str) -> str:
    value = value.strip()
    if "@" in value:
        return value.casefold()
    return re.sub(r"[ ()-]", "", value)


class AuthInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False, strict=True)


class OwnerLogin(AuthInput):
    shop_id: Identifier
    identifier: Annotated[str, Field(min_length=1, max_length=320)]
    password: Password

    @field_validator("identifier")
    @classmethod
    def normalize(cls, value: str) -> str:
        return normalize_login(value)


class OwnerRegistration(AuthInput):
    shop_name: Annotated[str, Field(min_length=1, max_length=160)]
    owner_name: Annotated[str, Field(min_length=1, max_length=160)]
    email_or_phone: Annotated[str, Field(min_length=1, max_length=320)]
    password: Annotated[str, Field(min_length=12, max_length=128)]
    seed_sample_menu: bool = True

    @field_validator("shop_name", "owner_name", mode="before")
    @classmethod
    def trim_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("email_or_phone")
    @classmethod
    def valid_contact(cls, value: str) -> str:
        contact = normalize_login(value)
        if not (re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", contact) and len(contact) <= 320
                or re.fullmatch(r"\+?[0-9]{7,15}", contact)):
            raise ValueError("Enter a valid email address or phone number")
        return contact

    @field_validator("password")
    @classmethod
    def strong_password(cls, value: str) -> str:
        if not (any(char.isalpha() for char in value) and
                any(not char.isalpha() and not char.isspace() for char in value)):
            raise ValueError("Include a letter and a number or symbol")
        return value


class VerifyOtp(AuthInput):
    challenge_id: Identifier
    code: Code


class PairDevice(AuthInput):
    shop_id: Identifier | None = None
    enrollment_code: Annotated[str, Field(min_length=32, max_length=128)]


class StaffLogin(AuthInput):
    shop_id: Identifier
    staff_id: Identifier
    pin: Pin


class NewStaff(AuthInput):
    role: Literal["CASHIER", "KITCHEN"]
    pin: Pin


class StaffChange(AuthInput):
    pin: Pin | None = None
    enabled: bool | None = None


class CustomerEntry(AuthInput):
    shop_id: Identifier
    exp: Annotated[int, Field(gt=0, le=253402300799)]
    sig: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class IssueEntry(AuthInput):
    valid_for_seconds: Annotated[int, Field(ge=60, le=31536000)] = 2592000


class GatewaySettings(AuthInput):
    account_id: Annotated[str, Field(min_length=1, max_length=96)] | None = None
    key_id: Annotated[str, Field(min_length=1, max_length=200)]
    key_secret: Annotated[str, Field(min_length=1, max_length=200)]
    webhook_secret: Annotated[str, Field(min_length=1, max_length=200)]
