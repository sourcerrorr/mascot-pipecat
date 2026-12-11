"""/config endpoint: read and switch STT / LLM / TTS providers and language at runtime."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import (
    AppLanguage,
    LLMProvider,
    STTProvider,
    TTSProvider,
    VOICE_MAP,
    settings,
)
from app.services.llm import get_agent
from app.services.stt import get_stt
from app.services.tts import get_tts

router = APIRouter(tags=["config"])


class ProvidersResponse(BaseModel):
    stt: str
    llm: str
    tts: str
    language: str
    stt_options: list[str]
    llm_options: list[str]
    tts_options: list[str]
    language_options: list[str]


class ProvidersUpdate(BaseModel):
    stt: str | None = None
    llm: str | None = None
    tts: str | None = None
    language: str | None = None


def _build_response() -> ProvidersResponse:
    return ProvidersResponse(
        stt=settings.stt.provider.value,
        llm=settings.llm.provider.value,
        tts=settings.tts.provider.value,
        language=settings.language.value,
        stt_options=[p.value for p in STTProvider],
        llm_options=[p.value for p in LLMProvider],
        tts_options=[p.value for p in TTSProvider],
        language_options=[l.value for l in AppLanguage],
    )


def _apply_language(lang: AppLanguage) -> None:
    """Apply voice map for the given language to STT and TTS settings."""
    settings.language = lang
    voices = VOICE_MAP.get(lang.value, {})
    if "stt_language" in voices:
        settings.stt.language = voices["stt_language"]
        get_stt.cache_clear()
    if "cartesia_voice" in voices:
        settings.tts.cartesia_voice = voices["cartesia_voice"]
    if "cartesia_language" in voices:
        settings.tts.cartesia_language = voices["cartesia_language"]
    if "deepgram_model" in voices:
        settings.tts.deepgram_model = voices["deepgram_model"]
    if "deepgram_model" not in voices and settings.tts.provider == TTSProvider.DEEPGRAM:
        settings.tts.provider = TTSProvider.CARTESIA
    get_tts.cache_clear()


@router.get("/config/providers")
async def get_providers() -> ProvidersResponse:
    return _build_response()


@router.put("/config/providers")
async def set_providers(body: ProvidersUpdate) -> ProvidersResponse:
    """Switch providers / language. New connections use the updated settings.
    Existing WebSocket connections keep theirs until they reconnect."""
    if body.language is not None:
        _apply_language(AppLanguage(body.language))
    if body.stt is not None:
        settings.stt.provider = STTProvider(body.stt)
        get_stt.cache_clear()
    if body.llm is not None:
        settings.llm.provider = LLMProvider(body.llm)
        get_agent.cache_clear()
    if body.tts is not None:
        settings.tts.provider = TTSProvider(body.tts)
        get_tts.cache_clear()
    return _build_response()
