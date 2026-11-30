from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from app.modules.auth_rbac.schemas import AuthInput, Identifier

Term = Annotated[str, Field(min_length=1, max_length=128)]
Language = Annotated[str, Field(min_length=2, max_length=24, pattern=r"^[a-zA-Z]{2,8}(-[a-zA-Z0-9]{2,8}){0,2}$")]


class SuggestedLine(AuthInput):
    item_id: Identifier
    quantity: Annotated[int, Field(ge=1, le=100)]
    modifiers: Annotated[list[Term], Field(max_length=30)]


class Extraction(AuthInput):
    items: Annotated[list[SuggestedLine], Field(max_length=50)]
    detected_language: Language
    confidence_score: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class ReplyInput(AuthInput):
    voice_request_id: Identifier
    template: Literal["check_order"] = "check_order"
    order_id: Identifier | None = None


class VoiceError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status, message)
        self.error_code = code
