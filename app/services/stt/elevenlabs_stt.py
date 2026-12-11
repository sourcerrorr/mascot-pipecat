"""ElevenLabs Scribe streaming STT over WebSocket.

Protocol: wss://api.elevenlabs.io/v1/speech-to-text/realtime
- Config via query params (model_id, language_code). Auth via xi-api-key header.
- Send audio as JSON with base64-encoded PCM, then a commit message.
- Receives partial_transcript and committed_transcript messages.
"""

import asyncio
import base64
import json
import logging
import time
from contextlib import suppress
from urllib.parse import urlencode

import websockets

from app.config import settings
from app.services.audio import DEFAULT_GATE_RMS, MIN_ACTIVE_RATIO, MIN_SPEECH_MS, rms
from app.services.stt.base import STT, STTSession

logger = logging.getLogger(__name__)

_EL_WS = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
_CLOSE_TIMEOUT_S = 3.0
_KEEPALIVE_S = 10.0
_SPARE_MAX_IDLE_S = 300.0

_background: set[asyncio.Task] = set()


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


def _build_url(model: str, language: str) -> str:
    params = {"model_id": model}
    if language:
        params["language_code"] = language
    return f"{_EL_WS}?{urlencode(params)}"


async def _connect(url: str, headers: dict[str, str], why: str):
    t0 = time.perf_counter()
    ws = await websockets.connect(url, additional_headers=headers)
    # Wait for session_started before sending audio
    raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
    msg = json.loads(raw)
    if msg.get("message_type") != "session_started":
        logger.warning("elevenlabs: expected session_started, got %s", msg.get("message_type"))
    logger.info("elevenlabs: %s socket open in %.0f ms", why, (time.perf_counter() - t0) * 1000)
    return ws


class ElevenLabsSTT(STT):
    def __init__(self, *, api_key: str, model: str, language: str) -> None:
        self._url = _build_url(model, language)
        self._headers = {"xi-api-key": api_key}
        self._spare: _Spare | None = None

    async def warm_up(self) -> None:
        if self._spare is None or not self._spare.alive:
            self._spare = _Spare(self._url, self._headers)

    def create_session(self) -> STTSession:
        spare, self._spare = self._spare, _Spare(self._url, self._headers)
        return _ElevenLabsSession(spare, self._url, self._headers)


class _Spare:
    def __init__(self, url: str, headers: dict[str, str]) -> None:
        self._url, self._headers = url, headers
        self._ws: asyncio.Future = asyncio.get_running_loop().create_future()
        self._ws.add_done_callback(lambda f: f.cancelled() or f.exception())
        self._task = _spawn(self._hold())

    def _reset_future(self) -> None:
        self._ws = asyncio.get_running_loop().create_future()
        self._ws.add_done_callback(lambda f: f.cancelled() or f.exception())

    async def _hold(self) -> None:
        while True:
            try:
                ws = await _connect(self._url, self._headers, "spare")
            except Exception as exc:  # noqa: BLE001
                self._ws.set_exception(exc)
                return
            if not self._ws.done():
                self._ws.set_result(ws)
            idle = 0.0
            try:
                while idle < _SPARE_MAX_IDLE_S:
                    await asyncio.sleep(_KEEPALIVE_S)
                    idle += _KEEPALIVE_S
                    await ws.ping()
                await ws.close()
            except websockets.ConnectionClosed:
                pass
            logger.info("elevenlabs: spare socket expired, reconnecting")
            self._reset_future()

    @property
    def alive(self) -> bool:
        return not self._task.done()

    async def take(self):
        ws = await self._ws
        self._task.cancel()
        await asyncio.wait([self._task])
        return ws


class _ElevenLabsSession(STTSession):
    def __init__(self, spare: _Spare | None, url: str, headers: dict[str, str]) -> None:
        self._url, self._headers = url, headers
        self._audio: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._finals: list[str] = []
        self._interim: str = ""
        self._committed = asyncio.Event()
        self._done = asyncio.Event()
        self._active_chunks = 0
        self._total_chunks = 0
        self._task = _spawn(self._run(spare))

    async def _open(self, spare: _Spare | None):
        if spare is not None:
            try:
                ws = await spare.take()
                if ws.close_code is None:
                    return ws
                logger.info("elevenlabs: spare socket was closed, reconnecting")
            except Exception:
                logger.warning("elevenlabs: spare socket failed, reconnecting", exc_info=True)
        return await _connect(self._url, self._headers, "new")

    async def _run(self, spare: _Spare | None) -> None:
        ws = reader = None
        try:
            ws = await self._open(spare)
            reader = asyncio.create_task(self._reader(ws))
            while (chunk := await self._audio.get()) is not None:
                audio_b64 = base64.b64encode(chunk).decode("ascii")
                await ws.send(json.dumps({
                    "message_type": "input_audio_chunk",
                    "audio_base_64": audio_b64,
                    "commit": False,
                    "sample_rate": 16000,
                }))
            # Signal end of speech
            await ws.send(json.dumps({
                "message_type": "input_audio_chunk",
                "audio_base_64": "",
                "commit": True,
                "sample_rate": 16000,
            }))
            await reader
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("elevenlabs session failed")
        finally:
            self._done.set()
            if reader is not None:
                reader.cancel()
            if ws is not None:
                with suppress(Exception):
                    await ws.close()

    async def _reader(self, ws) -> None:
        try:
            async for raw in ws:
                msg = json.loads(raw)
                msg_type = msg.get("message_type", "")
                if msg_type == "partial_transcript":
                    self._interim = msg.get("text", "")
                elif msg_type in ("committed_transcript", "committed_transcript_with_timestamps"):
                    text = msg.get("text", "")
                    if text:
                        self._finals.append(text)
                    self._interim = ""
                    self._committed.set()
                elif msg_type == "input_error":
                    logger.error("elevenlabs error: %s", msg.get("message", msg))
                    break
                elif msg_type == "session_ended":
                    break
        except websockets.ConnectionClosed:
            logger.debug("elevenlabs ws closed")

    def _current_transcript(self) -> str:
        parts = list(self._finals)
        if self._interim:
            parts.append(self._interim)
        return " ".join(parts).strip()

    async def feed(self, chunk: bytes) -> str | None:
        self._total_chunks += 1
        if rms(chunk) >= DEFAULT_GATE_RMS:
            self._active_chunks += 1
        self._audio.put_nowait(chunk)
        return self._current_transcript() or None

    def _has_enough_speech(self) -> bool:
        if self._total_chunks == 0:
            return False
        active_ms = self._active_chunks * 32
        ratio = self._active_chunks / self._total_chunks
        if active_ms < MIN_SPEECH_MS or ratio < MIN_ACTIVE_RATIO:
            logger.info(
                "elevenlabs: rejected by speech filter (active=%d ms, ratio=%.2f)",
                active_ms,
                ratio,
            )
            return False
        return True

    async def finish(self) -> str:
        t0 = time.perf_counter()
        before = self._current_transcript()
        self._audio.put_nowait(None)
        try:
            await asyncio.wait_for(self._committed.wait(), _CLOSE_TIMEOUT_S)
        except TimeoutError:
            logger.warning("elevenlabs: results not complete after %.1f s", _CLOSE_TIMEOUT_S)
        if settings.stt.audio_filter and not self._has_enough_speech():
            return ""
        result = self._current_transcript()
        logger.info(
            "elevenlabs finish: %.0f ms, at speech_end=%r final=%r",
            (time.perf_counter() - t0) * 1000,
            before[:80],
            result[:120],
        )
        return result

    def cancel(self) -> None:
        self._task.cancel()