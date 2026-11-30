import asyncio
import logging
from time import perf_counter

import anyio
from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError

from app.modules.auth_rbac.customer import Customer
from app.modules.auth_rbac.dependencies import Database, require_browser_proof

from .audio import read_audio, validate_duration
from .catalog import keyterms, load_menu, matches, validate_items
from .persistence import (
    admit, claim_reply, complete_attempt, fail_attempt, finish_reply, reap_abandoned, response_data,
    timeout_error,
)
from .providers import REPLIES, Transcript, VoiceProvider, normalized_language
from .schemas import Extraction, ReplyInput, VoiceError

DEADLINE_SECONDS = 3
router = APIRouter(prefix="/api/order/voice", tags=["customer voice"])
browser = [Depends(require_browser_proof)]
logger = logging.getLogger(__name__)


def elapsed_ms(start: float) -> int:
    return round((perf_counter() - start) * 1000)


@router.post("/extract", dependencies=browser)
async def extract(request: Request, principal: Customer, db: Database):
    principal.require("orders.own")
    key = request.headers.get("idempotency-key", "")
    if not 1 <= len(key) <= 128 or any(not 33 <= ord(char) <= 126 for char in key):
        raise VoiceError(422, "INVALID_INPUT", "A valid Idempotency-Key header is required.")
    settings = request.app.state.settings
    provider: VoiceProvider = request.app.state.voice
    audio = None
    attempt_id = None
    asr_ms = llm_ms = None
    try:
        async with asyncio.timeout(DEADLINE_SECONDS):
            audio = await read_audio(request)
            await run_in_threadpool(validate_duration, audio)
            attempt_id, existing = await run_in_threadpool(admit, db, principal, key, settings.daily_voice_cap_per_shop)
            if existing is not None:
                return response_data(attempt_id, existing)
            menu = await run_in_threadpool(load_menu, db, principal.shop_id)
            await run_in_threadpool(db.commit)
            try:
                start = perf_counter()
                spoken = await provider.transcribe(audio, settings.sarvam_asr_mode, keyterms(menu))
                asr_ms = elapsed_ms(start)
            finally:
                audio.buffer.close()
                audio = None
            language = normalized_language(spoken.language)
            transcript = spoken.text.strip()
            if (
                not menu or not transcript or len(transcript) > 4096
                or any(len(ids) > 1 for _, _, ids in matches(transcript, menu))
            ):
                result = Extraction(items=[], detected_language=language, confidence_score=0.0)
            else:
                start = perf_counter()
                output = await provider.extract(Transcript(transcript, language), menu)
                llm_ms = elapsed_ms(start)
                try:
                    result = Extraction.model_validate_json(output)
                except ValidationError:
                    raise VoiceError(422, "VOICE_UNGROUNDED", "Please choose items from the menu.") from None
                validate_items(result, menu)
                result.detected_language = language
            await run_in_threadpool(complete_attempt, db, principal, attempt_id, result, asr_ms, llm_ms)
            return response_data(attempt_id, result)
    except TimeoutError:
        if attempt_id:
            await run_in_threadpool(fail_attempt, db, attempt_id, "VOICE_TIMEOUT", asr_ms, llm_ms)
        raise timeout_error() from None
    except VoiceError as error:
        if attempt_id:
            await run_in_threadpool(fail_attempt, db, attempt_id, error.error_code, asr_ms, llm_ms)
        raise
    except asyncio.CancelledError:
        if attempt_id:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(fail_attempt, db, attempt_id, "VOICE_TIMEOUT", asr_ms, llm_ms)
        raise
    finally:
        if audio is not None:
            audio.buffer.close()


@router.post("/reply", dependencies=browser, response_model=None)
async def reply(body: ReplyInput, request: Request, principal: Customer, db: Database):
    principal.require("orders.own")
    try:
        async with asyncio.timeout(DEADLINE_SECONDS):
            language, should_speak = await run_in_threadpool(
                claim_reply, db, principal, body.voice_request_id, body.order_id,
            )
            localized = REPLIES.get(language)
            text, speaker = localized or REPLIES["en-IN"]
            if not should_speak or localized is None:
                return {"text": text}
            start = perf_counter()
            try:
                speech = await request.app.state.voice.speak(text, language, speaker)
            except VoiceError:
                return {"text": text}
            finally:
                await run_in_threadpool(finish_reply, db, body.voice_request_id, elapsed_ms(start))
            return Response(speech.content, media_type=speech.mime_type)
    except TimeoutError:
        raise timeout_error() from None


async def voice_maintenance(session_factory) -> None:
    def sweep():
        with session_factory() as db:
            reap_abandoned(db)

    while True:
        await asyncio.sleep(15)
        try:
            await run_in_threadpool(sweep)
        except SQLAlchemyError:
            logger.warning("Could not check for abandoned voice orders")
