# Mascot Talk Agent (MVP)

Real-time talking mascot. Goal of this MVP: validate the pipeline and **voice ↔ avatar sync**.

## Architecture
Mic audio → STT → LLM (streaming text + emotion) → TTS (streaming audio) → browser → Rive avatar

- **Backend (Python, `app/`)**: FastAPI. Single WebSocket `/talk` (`app/routers/talk.py`, protocol in its docstring):
  client sends speech_start / audio chunks / speech_end (or speech_cancel) / interrupt; server streams transcript,
  emotion, reply text, TTS audio, turn_end. Reply runs as a task; `interrupt` cancels it.
  User speaks again before the mascot answered (pause mid-sentence) → the reply's audio is held; at
  speech_end both utterances become one LLM message (held reply + its memory dropped); a misfire releases it.
- **VAD**: Silero in the browser (`@ricky0123/vad-web`), built by a teammate; streams speech to `/talk`.
  Input audio contract: PCM16, 16 kHz, mono.
- **STT**: switchable via `STT_PROVIDER` in `.env` (`app/config.py`, `app/services/stt/`): `faster_whisper`
  (default, transcribes on speech_end), `vosk` (streaming partials), `openrouter` (batch cloud Whisper),
  `deepgram` (cloud streaming; lowest latency). Local models live in `models/`.
  Batch providers can emit partials (`STT_PARTIALS=true`: background re-transcription, fast mode).
  New provider: batch model → subclass `BatchSTT` (implement `transcribe`); streaming model → subclass
  `STT` + own `STTSession`. Then add an enum value + a case in `get_stt()`.
- **LLM** (`app/services/llm/`): `create_agent` + `ChatOpenRouter`, streamed with `stream_mode="messages"`
  (model node only). Memory: `InMemorySaver`, one thread per WebSocket connection. Emotion = leading
  `<emotion>X</emotion>` tag parsed from the stream (not structured output: that would block streaming).
  Emotion set in `emotion.py` is a placeholder until the Rive state machine is designed.
  `LLM_PROVIDER=echo`: offline stand-in (streams "You said: …", cycles emotions) for frontend testing.
- **TTS**: switchable via `TTS_PROVIDER` (`app/services/tts/`): `deepgram` (Aura, English for now; streams,
  first audio ~0.3-0.7 s; fastest), `openrouter` (Gemini TTS; ~2 s per request, whole clip at once) or
  `kokoro` (local; ~1x real time on CPU; needs `espeak-ng`). Reply is split into chunks (`splitter.py`),
  each its own request and intoned on its own, so every cut is audible. Per provider (`TTS` attributes):
  `whole_sentences`, `short_first` (early first chunk; only if shorter text is faster), `max_parallel`
  (Deepgram 2: slower with 3-4 at once). Cuts never split a word. Requests run in parallel, audio in order.
  Browser schedules each audio chunk on arrival (gapless; chaining on `onended` crackled).
- **Latency**: `app.timing` logs per-turn stage times from speech_end (STT, LLM first token, TTS ttfb).
  Final STT runs off the receive loop with a timeout (`STT_FINISH_TIMEOUT_S`). LLM reasoning is off and
  OpenRouter routes by latency by default (`OPENROUTER_REASONING_EFFORT`, `OPENROUTER_PROVIDER_SORT`).
  On connect, `warm_up()` pre-opens STT/TTS connections and runs a throwaway LLM request (first is ~0.9 s
  slower). Deepgram keeps a spare socket open for the next utterance (connecting takes ~1 s).
- **Memory/RAG**: Qdrant (`qdrant-client`).
- **Frontend (`frontend/`, planned)**: Rive `.riv` avatar (`@rive-app/canvas`) + `wawa-lipsync` (npm).
  Lip sync runs in the browser on the audio actually being played → visemes drive Rive state machine inputs;
  emotion tag drives an emotion input. JS deps go in `frontend/package.json`, never `pyproject.toml`.

## Languages
MVP: English only. Full product must support 14: en, ru, es, de, fr, it, br (Portuguese–Brazil), tr, cs, fi,
sv, no, ko, hi. Keep this in mind when choosing STT/TTS models.

## Principles
- Streaming end-to-end; minimize time-to-first-audio.
- Sync is derived from played audio, not from server timing guesses.
- MVP scope: prefer simple and working over abstract and extensible.

## Dev
- Python 3.11–3.12 (Kokoro/torch constraint). Deps in `pyproject.toml`; install with `uv sync`.
- Secrets in `.env` (gitignored). Don't read or print it.
- Lint: `ruff check . && ruff format .` · Tests: `pytest` (`tests/conftest.py` blocks the real `.env`)
- Config: nested settings in `app/config.py`; `.env` names are `<GROUP>_<FIELD>` (e.g. `STT_PROVIDER`).

## Current status
- [x] .gitignore, pyproject.toml
- [x] Backend WebSocket skeleton (`/talk`)
- [x] Switchable STT (faster-whisper, vosk) wired into `/talk`
- [x] LLM agent streaming reply + emotion over `/talk`
- [x] Sentence splitter → TTS (switchable, like STT) → binary audio
- [ ] Frontend Rive + wawa-lipsync
- [ ] Emotion output → Rive inputs

## Commits
After changing the project, end the final message with one suggested commit message covering all changes
together: Conventional Commits style (`feat:`, `fix:`, `chore:`, `docs:`, `refactor:`, `test:`, `build:`),
medium-sized: a clear subject line (≤ 72 chars) plus 2–5 short bullets for the main changes. No more.

## Maintaining this file
Update CLAUDE.md when a **durable** fact changes: architecture, a stack choice, a key decision and its reason,
a new command, or a status item. Keep it short (aim < 80 lines):
- Edit or replace existing lines rather than appending; delete what's no longer true.
- One line per fact. No code dumps, changelogs, or per-session notes. Git history covers those.
- Don't duplicate what's obvious from the code or `pyproject.toml`.
