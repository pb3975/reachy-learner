from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Any, Callable, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from reachy_learning.config import Settings
from reachy_learning.version import deployment_revision
from reachy_learning.asl.simulated import SimulatedASLInput, SimulatedASLKind
from reachy_learning.audio.board import AudioBoardMonitor, sdk_opener
from reachy_learning.audio.cache import CachedTextToSpeech, VoiceCache, pcm_to_wav, split_sentences
from reachy_learning.audio.cues import CachedSoundCues, SilentSoundCues, SoundCuePort
from reachy_learning.audio.ports import (
    AudioCapturePort,
    AudioPlaybackPort,
    AudioStreamPort,
    AudioTurnLock,
    TextToSpeechError,
    TextToSpeechPort,
)
from reachy_learning.curriculum.utterances import preview_sentences
from reachy_learning.display.emulator import DeviceHub, EmulatorDisplay
from reachy_learning.display.labels import label_catalog
from reachy_learning.display.mapper import frame_from_snapshot
from reachy_learning.display.protocol import (
    DeviceAction,
    DeviceMode,
    FrameEnvelope,
    PROTOCOL_VERSION,
    TouchActionMessage,
)
from reachy_learning.display.transport import (
    DeviceTransportRuntime,
    reject_device_websocket,
    serve_device_websocket,
)
from reachy_learning.lessons import LessonEngine
from reachy_learning.lessons.mixed import (
    MAX_CORE_ITEMS_PER_SEGMENT,
    MAX_REVIEW_ITEMS,
    MAX_SEED,
)
from reachy_learning.progress import (
    CurriculumConfiguration,
    DashboardQuery,
    ParentProgressRepository,
    ProgressDatabase,
    build_learner_export,
)
from reachy_learning.robot.base import RobotPort
from reachy_learning.robot.mock import MockRobot
from reachy_learning.robot.mujoco import MuJoCoReachyRobot
from reachy_learning.robot.reachy import ReachyMiniRobot
from reachy_learning.lessons.state_machine import SessionState
from reachy_learning.robot.daemon import DaemonMonitor
from reachy_learning.web.presence import PresenceDevices, build_presence, register_presence_routes
from reachy_learning.speech.fake import FakeReachyMicrophone, FakeReachySpeaker, FixtureSpeechToText
from reachy_learning.speech.interpret import (
    AnswerInterpreterPort,
    MuseSparkInterpreter,
    RuleInterpreter,
    RulesFirstInterpreter,
)
from reachy_learning.speech.turns import VoiceTurnController
from reachy_learning.speech.mock_provider import MockSpeechProvider
from reachy_learning.speech.muse import create_muse_provider_factory
from reachy_learning.speech.provider import SpeechGateway, SpeechProvider
from reachy_learning.speech.realtime import serve_speech_websocket
from reachy_learning.speech.output import BrowserTextOrAudio, SpeechOutputPort
from reachy_learning.speech.reachy import ReachyMicrophone, ReachySpeaker
from reachy_learning.speech.stt import (
    NoSpeechDetected,
    SpeechToTextError,
    SpeechToTextPort,
    create_stt,
)


class MixedPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    math_items: int = Field(default=2, ge=1, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    phonics_items: int = Field(default=2, ge=1, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    # Geography is optional in an adventure; zero (the default) skips it.
    geography_items: int = Field(default=0, ge=0, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    asl_items: int = Field(default=2, ge=1, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    review_items: int = Field(default=3, ge=0, le=MAX_REVIEW_ITEMS, strict=True)
    # Omitted means "use this session's own seed"; a value pins the adventure.
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED, strict=True)
    breaks_after: list[Literal["math", "phonics", "geography", "asl"]] = Field(
        default_factory=lambda: ["phonics"], max_length=4
    )


LessonType = Literal["math", "phonics", "geography", "asl", "mixed"]


class StartSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    learner: str | None = Field(default=None, min_length=1, max_length=80)
    lesson_type: LessonType | None = None
    plan: MixedPlanRequest | None = None
    # Replaying a stored session is a developer/parent action; the child page
    # never sends a seed and the request is rejected when it does.
    seed: int | None = Field(default=None, ge=0, le=MAX_SEED, strict=True)


class ProfileNameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nickname: str = Field(min_length=1, max_length=80)


class ArchiveProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replacement_id: int | None = Field(default=None, ge=1, strict=True)


class CurriculumMixedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    math_items: int = Field(ge=1, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    phonics_items: int = Field(ge=1, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    geography_items: int = Field(default=0, ge=0, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    asl_items: int = Field(ge=1, le=MAX_CORE_ITEMS_PER_SEGMENT, strict=True)
    review_items: int = Field(ge=0, le=MAX_REVIEW_ITEMS, strict=True)
    breaks_after: list[Literal["math", "phonics", "geography", "asl"]] = Field(max_length=4)


class CurriculumGeographyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Spoken capital naming (a free spoken answer against the bank's capital
    # list) is a parent's opt-in; recognition and choice questions are always on.
    naming: bool = False


class CurriculumRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled_lessons: list[LessonType] = Field(min_length=1, max_length=5)
    default_lesson: LessonType
    mixed: CurriculumMixedRequest
    geography: CurriculumGeographyRequest = Field(default_factory=CurriculumGeographyRequest)


class AnswerRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=100)
    # How the child page produced the answer: typed, or a tapped speech proposal
    # (with the transcript it came from). Omitted fields keep the old behaviour.
    confirmation: Literal["typed", "tap"] = "typed"
    transcript: str | None = Field(default=None, min_length=1, max_length=100)


class ASLConfirmationRequest(BaseModel):
    activity_id: str = Field(min_length=1, max_length=100)


class ResolvedVoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    lang: str | None = Field(default=None, max_length=40)
    local_service: bool | None = None
    default: bool | None = None
    selection: Literal["exact_override", "local_english", "browser_default"]


class PresentationAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1, strict=True)
    action: Literal["start", "pause", "resume", "complete", "error", "interrupt"]
    client_id: str = Field(min_length=1, max_length=100)
    detail: str | None = Field(default=None, max_length=500)
    resolved_voice: ResolvedVoiceRequest | None = None


class FakeTranscriptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fixture_id: str = Field(default="four", min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")
    transcript: str | None = Field(default=None, min_length=1, max_length=100)


class SimulatedASLRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["unavailable", "no_hand", "candidate_letter", "error"]
    candidate_letter: str | None = Field(default=None, min_length=1, max_length=1)
    detail: str | None = Field(default=None, max_length=160)


MAX_AUDIO_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class AudioDevices:
    """Injected physical-audio backends; tests supply deterministic fakes."""

    tts: TextToSpeechPort | None = None
    playback: AudioPlaybackPort | None = None
    capture: AudioCapturePort | None = None
    stream: AudioStreamPort | None = None


def _build_robot(settings: Settings) -> RobotPort:
    if settings.robot_adapter == "mujoco":
        return MuJoCoReachyRobot(motion_profile=settings.reachy_motion_profile)
    if settings.robot_adapter == "reachy":
        return ReachyMiniRobot(
            port=settings.reachy_daemon_port,
            duration_seconds=settings.reachy_motion_duration_seconds,
            motion_scale=settings.reachy_motion_scale,
            motion_profile=settings.reachy_motion_profile,
        )
    return MockRobot()


def _build_reachy_speaker(
    settings: Settings,
    audio: AudioDevices,
    turn_lock: AudioTurnLock,
    wrap_cues: Callable[[SoundCuePort], SoundCuePort] = lambda cues: cues,
) -> ReachySpeaker:
    tts = audio.tts
    if tts is None:
        if settings.tts_engine == "fake":
            from reachy_learning.audio.fakes import FakeTextToSpeech

            tts = FakeTextToSpeech()
        else:
            from reachy_learning.audio.piper import PiperTextToSpeech

            tts = PiperTextToSpeech(
                voice_path=settings.tts_voice_path,
                rate=settings.voice_profile.rate,
                volume=settings.voice_profile.volume,
                speaker_id=settings.tts_speaker_id,
            )
    if settings.voice_cache_root is not None and settings.voice_cache_voice:
        tts = CachedTextToSpeech(
            VoiceCache(settings.voice_cache_root / settings.voice_cache_voice), tts
        )
    playback = audio.playback
    if playback is None:
        from reachy_learning.audio.gstreamer import GStreamerPlayback

        playback = GStreamerPlayback(device_description=settings.audio_device_description)
    cues: SoundCuePort = SilentSoundCues()
    if settings.sound_cues == "on" and settings.voice_cache_root is not None:
        cues = CachedSoundCues(settings.voice_cache_root / "cues")
    return ReachySpeaker(tts=tts, playback=playback, turn_lock=turn_lock, cues=wrap_cues(cues))


def _build_capture(settings: Settings, audio: AudioDevices) -> AudioCapturePort:
    if audio.capture is not None:
        return audio.capture
    from reachy_learning.audio.gstreamer import GStreamerCapture

    return GStreamerCapture(device_description=settings.audio_device_description)


def _build_stream(settings: Settings, audio: AudioDevices) -> AudioStreamPort:
    if audio.stream is not None:
        return audio.stream
    from reachy_learning.audio.gstreamer import GStreamerStream

    return GStreamerStream(device_description=settings.audio_device_description)


def _build_answer_interpreter(settings: Settings) -> AnswerInterpreterPort:
    """Rules first; the Muse Spark model only for the residue, and only when selected."""
    model: AnswerInterpreterPort | None = None
    if settings.answer_interpreter == "muse_spark":
        model = MuseSparkInterpreter(
            api_key=settings.muse_api_key,
            url=settings.muse_spark_url,
            model=settings.muse_spark_model,
            timeout_seconds=settings.interpreter_timeout_seconds,
        )
    return RulesFirstInterpreter(RuleInterpreter(), model, sure_threshold=settings.voice_confidence_threshold)


def _build_speech_provider_factory(settings: Settings) -> Callable[[], SpeechProvider] | None:
    if settings.speech_provider == "mock":
        return MockSpeechProvider
    if settings.speech_provider == "muse":
        return create_muse_provider_factory(settings)
    return None


def create_app(
    settings: Settings | None = None,
    speech_to_text: SpeechToTextPort | None = None,
    audio: AudioDevices | None = None,
    speech_provider_factory: Callable[[], SpeechProvider] | None = None,
    answer_interpreter: AnswerInterpreterPort | None = None,
    audio_board: AudioBoardMonitor | None = None,
    presence_devices: PresenceDevices | None = None,
    daemon_monitor: DaemonMonitor | None = None,
) -> FastAPI:
    resolved = settings or Settings.from_environment()
    devices = audio or AudioDevices()
    physical_robot = _build_robot(resolved)
    database = ProgressDatabase(resolved.database_path)
    parent_progress = ParentProgressRepository(database)
    turn_lock = AudioTurnLock()
    # Presence (moves, idle life, face tracking) wraps the robot adapter; the
    # engine below is referenced lazily by these callables.
    presence = build_presence(
        resolved,
        robot=physical_robot,
        session_id=lambda: engine.session.session_id if engine.session is not None else None,
        audio_busy=lambda: audio_busy(),
        session_live=lambda: engine.has_live_session,
        grading=lambda: engine.machine.state is SessionState.EVALUATING,
        devices=presence_devices,
        daemon=daemon_monitor,
    )
    robot = presence.robot
    speech_output: SpeechOutputPort
    if resolved.speech_output_adapter == "fake":
        speech_output = FakeReachySpeaker()
        speech_owner = "fake_reachy_speaker"
    elif resolved.speech_output_adapter == "reachy":
        speech_output = _build_reachy_speaker(resolved, devices, turn_lock, wrap_cues=presence.wrap_cues)
        speech_owner = "reachy_speaker"
    else:
        speech_output = BrowserTextOrAudio()
        speech_owner = "browser"
    engine = LessonEngine(
        database=database,
        robot=robot,
        speech_output=speech_output,
        random_seed=resolved.random_seed,
        voice_profile=resolved.voice_profile,
        presentation_watchdog_seconds=resolved.presentation_watchdog_seconds,
        speech_owner=speech_owner,
    )
    engine.presentation.on_activate = presence.director.on_activate
    stt = speech_to_text or create_stt(resolved)
    fake_speaker = speech_output if isinstance(speech_output, FakeReachySpeaker) else None
    reachy_speaker = speech_output if isinstance(speech_output, ReachySpeaker) else None
    if reachy_speaker is not None:
        reachy_speaker.on_transition = lambda revision, action, detail: engine.acknowledge_presentation(
            revision=revision,
            action=action,
            client_id=ReachySpeaker.CLIENT_ID,
            detail=detail,
        )
    fake_microphone = (
        FakeReachyMicrophone(
            stt=FixtureSpeechToText(),
            speaker_active=lambda: engine.presentation.input_gated,
        )
        if resolved.microphone_adapter == "fake"
        else None
    )
    reachy_microphone: ReachyMicrophone | None = None
    provider_factory = speech_provider_factory or _build_speech_provider_factory(resolved)
    speech_gateway = (
        SpeechGateway(
            provider_factory,
            turn_lock=turn_lock,
            input_gated=lambda: engine.presentation.input_gated,
            # A file-mode microphone holds the turn itself; a streamed microphone
            # is the gateway's own session, so it must not count as "busy".
            capture_busy=lambda: (
                reachy_microphone is not None
                and reachy_microphone.mode == "file"
                and reachy_microphone.active
            ),
        )
        if provider_factory is not None
        else None
    )
    if resolved.microphone_adapter == "reachy":
        stream_mode = resolved.microphone_stt == "stream" and speech_gateway is not None
        reachy_microphone = ReachyMicrophone(
            capture=_build_capture(resolved, devices),
            stt=stt,
            turn_lock=turn_lock,
            speaker_active=lambda: engine.presentation.input_gated,
            max_seconds=resolved.microphone_max_seconds,
            mode="stream" if stream_mode else "file",
            stream=_build_stream(resolved, devices) if stream_mode else None,
            gateway=speech_gateway if stream_mode else None,
        )
    board: AudioBoardMonitor | None = audio_board
    if board is None and (resolved.microphone_adapter == "reachy" or resolved.speech_output_adapter == "reachy"):
        board = AudioBoardMonitor(
            sdk_opener(),
            silent_streak=lambda: reachy_microphone.consecutive_silent if reachy_microphone is not None else 0,
        )
    elif board is not None and reachy_microphone is not None:
        board.silent_streak = lambda: reachy_microphone.consecutive_silent
    voice_turns: VoiceTurnController | None = None
    if reachy_microphone is not None:
        voice_turns = VoiceTurnController(
            engine=engine,
            microphone=reachy_microphone,
            interpreter=answer_interpreter or _build_answer_interpreter(resolved),
            auto_listen=resolved.auto_listen == "on",
            confirmation=resolved.voice_confirmation,
            threshold=resolved.voice_confidence_threshold,
            audio_ready=board.ready if board is not None else (lambda: True),
        )
        if board is not None:
            board.on_recovered = voice_turns.resume
    capture_cancellers: list[Callable[[], None]] = []
    if fake_microphone:
        capture_cancellers.append(fake_microphone.cancel)
    if reachy_microphone:
        capture_cancellers.append(reachy_microphone.cancel)
    if speech_gateway:
        capture_cancellers.append(speech_gateway.cancel)

    def cancel_all_captures() -> None:
        for canceller in capture_cancellers:
            canceller()

    if capture_cancellers:
        engine.presentation.set_capture_canceller(cancel_all_captures)
    simulated_asl = SimulatedASLInput() if resolved.asl_input_adapter == "simulated" else None
    emulator_display = EmulatorDisplay()
    device_hub = DeviceHub(
        stale_seconds=resolved.device_stale_seconds,
        max_retries=resolved.device_retry_limit,
    )
    static_dir = Path(__file__).parent / "static"
    templates_dir = Path(__file__).parent / "templates"

    def audio_busy() -> bool:
        """True while a lesson turn owns Reachy's audio; the watchdog stays out of the way."""
        if turn_lock.owner is not None or engine.presentation.input_gated:
            return True
        return reachy_microphone is not None and reachy_microphone.active

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if board is not None and resolved.audio_board_watchdog == "on":
            board.start_watchdog(interval_seconds=resolved.audio_board_watchdog_interval_seconds, busy=audio_busy)
        if reachy_speaker is not None:
            loop = asyncio.get_running_loop()

            def dispatch(callback):
                try:
                    loop.call_soon_threadsafe(callback)
                except RuntimeError:
                    callback()

            reachy_speaker.dispatch = dispatch
            if voice_turns is not None:
                voice_turns.dispatch = dispatch
        presence.start()
        yield
        presence.stop()
        if board is not None:
            board.stop_watchdog()
        if reachy_microphone is not None:
            reachy_microphone.close()
        if reachy_speaker is not None:
            reachy_speaker.close()
        robot.close()

    app = FastAPI(
        title="Reachy Learning Buddy", version="0.1.0", lifespan=lifespan
    )
    app.state.engine = engine
    app.state.database = database
    app.state.emulator_display = emulator_display
    app.state.device_hub = device_hub
    app.state.fake_speaker = fake_speaker
    app.state.fake_microphone = fake_microphone
    app.state.reachy_speaker = reachy_speaker
    app.state.reachy_microphone = reachy_microphone
    app.state.speech_gateway = speech_gateway
    app.state.voice_turns = voice_turns
    app.state.audio_board = board
    app.state.robot = robot
    app.state.presence = presence
    app.state.audio_turn_lock = turn_lock
    app.state.simulated_asl = simulated_asl
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    def publish_device_frame():
        profile = database.get_active_profile()
        curriculum = database.get_curriculum(profile.learner_id)
        frame = frame_from_snapshot(
            engine.snapshot(developer=False), enabled_lessons=curriculum.enabled_lessons
        )
        emulator_display.render(frame)
        return frame

    publish_device_frame()

    allowed_logins = {login.casefold() for login in resolved.tailnet_allowed_logins}

    def tailnet_identity_allowed(headers) -> bool:
        """Tailscale Serve stamps the caller's login on proxied requests; loopback callers carry none."""
        if not allowed_logins:
            return True
        login = headers.get("tailscale-user-login")
        if login is None:
            return True
        return login.strip().casefold() in allowed_logins

    @app.middleware("http")
    async def mirror_device_state(request, call_next):
        if request.url.path != "/health" and not tailnet_identity_allowed(request.headers):
            return Response(
                content='{"detail":"This page is limited to the owner\'s tailnet account"}',
                status_code=403,
                media_type="application/json",
            )
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            publish_device_frame()
        return response

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/child")

    @app.get("/child", include_in_schema=False)
    async def child_view() -> FileResponse:
        return FileResponse(templates_dir / "child.html")

    @app.get("/console", include_in_schema=False)
    async def console_view() -> FileResponse:
        return FileResponse(templates_dir / "console.html")

    @app.get("/emulator/esp32", include_in_schema=False)
    async def esp32_emulator_view() -> FileResponse:
        return FileResponse(templates_dir / "emulator.html")

    source_commit = deployment_revision()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {
            "status": "ok",
            "robot": resolved.robot_adapter,
            "source_commit": source_commit,
        }

    @app.get("/api/stt/status")
    async def stt_status() -> dict[str, str | bool]:
        return await run_in_threadpool(stt.status)

    @app.post("/api/stt/transcribe")
    async def transcribe_audio(
        audio: UploadFile = File(...),
    ) -> dict[str, str | float]:
        try:
            engine.require_presentation_finished()
        except RuntimeError as exc:
            await audio.close()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        content_type = (audio.content_type or "").split(";", 1)[0]
        if not (content_type.startswith("audio/") or content_type == "application/octet-stream"):
            raise HTTPException(status_code=415, detail="Upload must be an audio recording")
        content = await audio.read(MAX_AUDIO_BYTES + 1)
        await audio.close()
        if not content:
            raise HTTPException(status_code=400, detail="Audio recording is empty")
        if len(content) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio recording is too large")

        suffixes = {
            "audio/webm": ".webm",
            "audio/ogg": ".ogg",
            "audio/wav": ".wav",
            "audio/x-wav": ".wav",
            "audio/mp4": ".m4a",
        }
        suffix = suffixes.get(content_type, ".audio")
        try:
            with tempfile.TemporaryDirectory(prefix="reachy-upload-") as directory:
                recording = Path(directory) / f"recording{suffix}"
                recording.write_bytes(content)
                transcript = await run_in_threadpool(stt.transcribe, recording)
        except NoSpeechDetected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except SpeechToTextError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return transcript.as_dict()

    @app.get("/api/state")
    async def state(
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        return engine.snapshot(developer=developer)

    @app.get("/api/child/config")
    async def child_configuration() -> dict[str, object]:
        profile = database.get_active_profile()
        curriculum = database.get_curriculum(profile.learner_id)
        return {
            "learner": {"nickname": profile.nickname},
            "curriculum": curriculum.public_dict(),
            "emulation": {
                "fake_microphone": fake_microphone is not None,
                "speech_owner": engine.presentation.owner_kind,
                "microphone": resolved.microphone_adapter,
                "speech_output": resolved.speech_output_adapter,
                "streaming_speech": speech_gateway is not None,
                "microphone_mode": reachy_microphone.mode if reachy_microphone else "file",
                "auto_listen": voice_turns is not None and voice_turns.auto_listen,
                "voice_confirmation": voice_turns.confirmation if voice_turns is not None else "tap",
            },
            "labels": label_catalog(),
        }

    @app.get("/api/parent/whoami")
    async def parent_whoami(request: Request) -> dict[str, object]:
        """Whether this request arrived through the tailnet proxy with an identity; never the identity itself."""
        login = request.headers.get("tailscale-user-login")
        return {
            "via_tailnet": login is not None,
            "identity_checked": bool(allowed_logins),
            "allowed": tailnet_identity_allowed(request.headers),
        }

    @app.get("/api/parent/profiles")
    async def list_profiles() -> dict[str, object]:
        profiles = database.list_profiles()
        active = database.get_active_profile()
        return {
            "active_profile_id": active.learner_id,
            "profiles": [profile.public_dict() for profile in profiles],
        }

    @app.post("/api/parent/profiles", status_code=201)
    async def create_profile(payload: ProfileNameRequest) -> dict[str, object]:
        try:
            return {"profile": database.create_profile(payload.nickname).public_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/api/parent/profiles/{learner_id}")
    async def rename_profile(
        learner_id: int, payload: ProfileNameRequest
    ) -> dict[str, object]:
        try:
            return {
                "profile": database.rename_profile(
                    learner_id, payload.nickname
                ).public_dict()
            }
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/parent/profiles/{learner_id}/activate")
    async def activate_profile(learner_id: int) -> dict[str, object]:
        if engine.has_live_session:
            raise HTTPException(
                status_code=409,
                detail="Stop the active session before changing the active learner",
            )
        try:
            return {"profile": database.activate_profile(learner_id).public_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/parent/profiles/{learner_id}/archive")
    async def archive_profile(
        learner_id: int, payload: ArchiveProfileRequest
    ) -> dict[str, object]:
        if engine.has_live_session:
            raise HTTPException(
                status_code=409,
                detail="Stop the active session before archiving a learner",
            )
        try:
            profile = database.archive_profile(
                learner_id, replacement_id=payload.replacement_id
            )
            return {
                "profile": profile.public_dict(),
                "active_profile_id": database.get_active_profile().learner_id,
            }
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/parent/learners/{learner_id}/dashboard")
    async def parent_dashboard(
        learner_id: int,
        lesson_type: Literal["all", "math", "phonics", "geography", "asl", "mixed"] = "all",
        history_range: Literal["recent", "all"] = Query(default="recent", alias="range"),
    ) -> dict[str, object]:
        try:
            return parent_progress.dashboard(
                DashboardQuery(learner_id, lesson_type, history_range)
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/parent/learners/{learner_id}/sessions/{session_id}")
    async def parent_session_detail(
        learner_id: int, session_id: int
    ) -> dict[str, object]:
        try:
            return parent_progress.session_detail(learner_id, session_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/parent/learners/{learner_id}/curriculum")
    async def get_curriculum(learner_id: int) -> dict[str, object]:
        try:
            return database.get_curriculum(
                learner_id, allow_archived=True
            ).public_dict()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.put("/api/parent/learners/{learner_id}/curriculum")
    async def save_curriculum(
        learner_id: int, payload: CurriculumRequest
    ) -> dict[str, object]:
        try:
            values = payload.mixed.model_dump()
            configuration = CurriculumConfiguration(
                enabled_lessons=tuple(payload.enabled_lessons),
                default_lesson=payload.default_lesson,
                math_items=values["math_items"],
                phonics_items=values["phonics_items"],
                geography_items=values["geography_items"],
                asl_items=values["asl_items"],
                review_items=values["review_items"],
                breaks_after=tuple(values["breaks_after"]),
                geography_naming=payload.geography.naming,
            )
            return database.save_curriculum(
                learner_id, configuration
            ).public_dict()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def cached_voices() -> list[dict[str, object]]:
        root = resolved.voice_cache_root
        if root is None or not root.is_dir():
            return []
        voices: list[dict[str, object]] = []
        for index in sorted(root.glob("*/index.json"))[:32]:
            try:
                cache = VoiceCache(index.parent)
            except TextToSpeechError:
                continue
            voices.append(
                {
                    "voice": cache.voice,
                    "engine": cache.engine,
                    "clips": len(cache),
                    "preview_ready": not cache.missing(preview_sentences()),
                    "active": cache.voice == resolved.voice_cache_voice,
                }
            )
        return voices

    def cue_directory() -> CachedSoundCues | None:
        root = resolved.voice_cache_root
        if root is None or not (root / "cues" / "index.json").is_file():
            return None
        try:
            return CachedSoundCues(root / "cues")
        except (ValueError, OSError):
            return None

    @app.get("/api/parent/voices")
    async def parent_voices() -> dict[str, object]:
        engine = reachy_speaker.tts.describe() if reachy_speaker is not None else None
        cues = cue_directory()
        return {
            "speech_output": resolved.speech_output_adapter,
            "active": engine,
            "sound_cues": {"enabled": resolved.sound_cues == "on", "names": cues.names() if cues else []},
            "cached_voices": cached_voices(),
            "piper": {
                "voice": resolved.tts_voice_path.stem,
                "speaker_id": resolved.tts_speaker_id,
                "preview_available": resolved.tts_engine == "piper" and resolved.tts_voice_path.is_file(),
            },
            "preview_sentences": preview_sentences(),
        }

    @app.get("/api/parent/voices/preview")
    async def parent_voice_preview(
        voice: str = Query(default="", max_length=64, pattern=r"^[a-z0-9_-]*$"),
        speaker_id: int | None = Query(default=None, ge=0, le=10_000),
        cue: str = Query(default="", max_length=16, pattern=r"^[a-z]*$"),
    ) -> Response:
        """WAV of the fixed preview sentences from one cached voice or one Piper speaker, or one sound cue."""
        if cue:
            cues = cue_directory()
            clip = cues.clip(cue) if cues else None
            if clip is None:
                raise HTTPException(status_code=404, detail="Unknown sound cue")
            return Response(content=pcm_to_wav(clip.pcm, clip.sample_rate), media_type="audio/wav")
        if voice:
            root = resolved.voice_cache_root
            if root is None or not (root / voice / "index.json").is_file():
                raise HTTPException(status_code=404, detail="Unknown cached voice")
            try:
                cache = VoiceCache(root / voice)
            except TextToSpeechError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            pause = bytes(int(cache.sample_rate * 0.35) * 2)
            parts: list[bytes] = []
            for sentence in preview_sentences():
                pcm = cache.get(sentence)
                if pcm is None:
                    raise HTTPException(status_code=409, detail="Preview sentences are not cached for this voice")
                parts.extend([pcm, pause])
            return Response(content=pcm_to_wav(b"".join(parts), cache.sample_rate), media_type="audio/wav")
        if resolved.tts_engine != "piper" or not resolved.tts_voice_path.is_file():
            raise HTTPException(status_code=409, detail="Piper preview is not available on this server")
        from reachy_learning.audio.piper import PiperTextToSpeech

        engine = PiperTextToSpeech(
            voice_path=resolved.tts_voice_path,
            rate=resolved.voice_profile.rate,
            volume=resolved.voice_profile.volume,
            speaker_id=speaker_id if speaker_id is not None else resolved.tts_speaker_id,
        )
        try:
            clips = await run_in_threadpool(
                lambda: [engine.synthesize(sentence) for sentence in preview_sentences()]
            )
        except TextToSpeechError as exc:
            raise HTTPException(status_code=409, detail=str(exc)[:160]) from exc
        rate = clips[0].sample_rate
        pause = bytes(int(rate * 0.35) * 2)
        return Response(content=pcm_to_wav(b"".join(clip.pcm + pause for clip in clips), rate), media_type="audio/wav")

    @app.get("/api/parent/learners/{learner_id}/export")
    async def export_learner(learner_id: int) -> Response:
        try:
            profile = database.get_profile(learner_id)
            archive = await run_in_threadpool(
                build_learner_export, database, learner_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        filename = f"reachy-learner-{profile.slug}.zip"
        return Response(
            content=archive,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/session/start")
    async def start_session(
        payload: StartSessionRequest,
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        try:
            if payload.seed is not None and not developer:
                raise ValueError("Replaying a seed requires the developer view")
            if payload.learner is None:
                profile = database.get_active_profile()
                curriculum = database.get_curriculum(profile.learner_id)
                lesson_type = payload.lesson_type or curriculum.default_lesson
                if lesson_type not in curriculum.enabled_lessons:
                    raise ValueError("That lesson is not enabled for the active learner")
                plan = (
                    payload.plan.model_dump()
                    if payload.plan is not None
                    else curriculum.mixed_plan()
                    if lesson_type == "mixed"
                    else None
                )
                learner_slug = profile.slug
            else:
                learner_slug = payload.learner
                lesson_type = payload.lesson_type or "math"
                plan = payload.plan.model_dump() if payload.plan is not None else None
            engine.start(learner_slug, lesson_type, plan, seed=payload.seed)
            return engine.snapshot(developer=developer)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/session/stop")
    async def stop_session(
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        engine.stop()
        return engine.snapshot(developer=developer)

    @app.post("/api/session/continue")
    async def continue_session(
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        try:
            engine.require_presentation_finished()
            engine.continue_lesson()
            return engine.snapshot(developer=developer)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/answer")
    async def answer(
        payload: AnswerRequest,
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        try:
            engine.require_presentation_finished()
            if payload.confirmation == "tap" or payload.transcript is not None:
                engine.submit_answer(
                    payload.answer,
                    transcript=payload.transcript,
                    confirmation=payload.confirmation,
                )
            else:
                engine.submit_answer(payload.answer)
            return engine.snapshot(developer=developer)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/asl/confirm")
    async def confirm_asl_practice(
        payload: ASLConfirmationRequest,
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        try:
            engine.require_presentation_finished()
            engine.confirm_asl_practice(payload.activity_id)
            return engine.snapshot(developer=developer)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/control/{action}")
    async def control(
        action: str,
        developer: bool = Query(default=False),
    ) -> dict[str, object]:
        try:
            if action == "hint":
                engine.require_presentation_finished()
                engine.hint()
            elif action == "skip":
                engine.require_presentation_finished()
                engine.skip()
            elif action == "repeat":
                engine.require_presentation_finished()
                engine.repeat()
            elif action == "continue":
                engine.require_presentation_finished()
                engine.continue_lesson()
            elif action == "correct":
                engine.require_presentation_finished()
                question = engine.session.question if engine.session else None
                if question is None:
                    raise RuntimeError("No question is active")
                engine.submit_answer(question.expected_answer)
            elif action == "incorrect":
                engine.require_presentation_finished()
                engine.submit_answer("not-the-answer")
            else:
                raise HTTPException(status_code=404, detail=f"Unknown action: {action}")
            return engine.snapshot(developer=developer)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/presentation/ack")
    async def acknowledge_presentation(
        payload: PresentationAcknowledgementRequest,
        developer: bool = Query(default=False),
    ) -> dict[str, Any]:
        try:
            if engine.presentation.owner_kind != "browser":
                raise RuntimeError(
                    f"{engine.presentation.owner_kind} owns the presentation lifecycle; "
                    "displays cannot acknowledge speech"
                )
            acknowledgement = engine.acknowledge_presentation(
                revision=payload.revision,
                action=payload.action,
                client_id=payload.client_id,
                detail=payload.detail,
                resolved_voice=(
                    payload.resolved_voice.model_dump(exclude_none=True)
                    if payload.resolved_voice is not None
                    else None
                ),
            )
            snapshot = engine.snapshot(developer=developer)
            snapshot["presentation_acknowledgement"] = acknowledgement
            return snapshot
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/presentation/control/{action}")
    async def control_presentation(
        action: str,
        developer: bool = Query(default=False),
    ) -> dict[str, Any]:
        try:
            if action == "repeat":
                engine.require_presentation_finished()
                engine.repeat()
                acknowledgement = {"accepted": True, "duplicate": False, "stale": False}
            else:
                acknowledgement = engine.control_presentation(action)
            snapshot = engine.snapshot(developer=developer)
            snapshot["presentation_acknowledgement"] = acknowledgement
            return snapshot
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/device/frame")
    async def device_frame() -> dict[str, object]:
        return FrameEnvelope(frame=publish_device_frame()).model_dump(mode="json")

    @app.get("/api/device/config")
    async def device_configuration() -> dict[str, object]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "enabled": resolved.display_adapter == "emulator",
            "reconnect_base_seconds": resolved.device_reconnect_base_seconds,
            "reconnect_max_seconds": resolved.device_reconnect_max_seconds,
            "labels": label_catalog(),
        }

    @app.get("/api/device/diagnostics")
    async def device_diagnostics() -> dict[str, object]:
        audio_board_state = await run_in_threadpool(board.snapshot) if board is not None else None
        return {
            "enabled": resolved.display_adapter == "emulator",
            "protocol_version": PROTOCOL_VERSION,
            "logical_viewport": {"width": 480, "height": 480},
            "transport": device_hub.diagnostics(),
            "frame_revision": publish_device_frame().revision,
            "fake_speaker": fake_speaker.snapshot() if fake_speaker else None,
            "fake_microphone": fake_microphone.snapshot() if fake_microphone else None,
            "simulated_asl": simulated_asl.snapshot() if simulated_asl else None,
            "reachy_speaker": reachy_speaker.snapshot() if reachy_speaker else None,
            "reachy_microphone": reachy_microphone.snapshot() if reachy_microphone else None,
            "speech_gateway": speech_gateway.snapshot() if speech_gateway else None,
            "voice_turns": voice_turns.snapshot() if voice_turns else None,
            "physical_robot": robot.diagnostics() if isinstance(physical_robot, ReachyMiniRobot) else None,
            "presence": presence.snapshot(),
            "audio_turn": turn_lock.snapshot(),
            "audio_board": audio_board_state,
        }

    register_presence_routes(
        app,
        presence,
        playback=reachy_speaker.playback if reachy_speaker is not None else None,
        turn_lock=turn_lock,
        session_live=lambda: engine.has_live_session,
        caller_allowed=lambda request: tailnet_identity_allowed(request.headers),
    )

    @app.post("/api/parent/audio/reset")
    async def parent_audio_reset(request: Request) -> dict[str, object]:
        """Deliberate soft reboot of a halted audio board; loopback and allowlisted tailnet callers only."""
        client_host = request.client.host if request.client else ""
        if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            raise HTTPException(status_code=403, detail="Audio reset is only available locally")
        if board is None or not board.available:
            raise HTTPException(status_code=409, detail="Reachy audio board control is not available on this server")
        if board.resetting:
            raise HTTPException(status_code=409, detail="An audio reset is already running")
        if reachy_microphone is not None:
            reachy_microphone.cancel()
        outcome = await run_in_threadpool(board.reset)
        return {"outcome": outcome, "audio_board": board.snapshot(probe=False)}

    def require_reachy_microphone() -> ReachyMicrophone:
        if reachy_microphone is None:
            raise HTTPException(status_code=409, detail="Reachy microphone is not enabled")
        return reachy_microphone

    def microphone_status(microphone: ReachyMicrophone) -> dict[str, object]:
        snapshot = microphone.snapshot()
        snapshot["voice_turn"] = voice_turns.public_state() if voice_turns is not None else None
        return snapshot

    @app.post("/api/microphone/start")
    async def reachy_microphone_start() -> dict[str, object]:
        microphone = require_reachy_microphone()
        try:
            engine.require_presentation_finished()
            if engine.session is None or engine.session.question is None:
                raise RuntimeError("The microphone only listens for a scored question")
            if microphone.mode == "file" and speech_gateway is not None and speech_gateway.active:
                raise RuntimeError("Reachy audio is busy: a streaming speech session is open")
            microphone.start()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return microphone_status(microphone)

    @app.post("/api/microphone/stop")
    async def reachy_microphone_stop() -> dict[str, object]:
        microphone = require_reachy_microphone()
        microphone.stop()
        return microphone_status(microphone)

    @app.post("/api/microphone/cancel")
    async def reachy_microphone_cancel() -> dict[str, object]:
        microphone = require_reachy_microphone()
        microphone.cancel()
        return microphone_status(microphone)

    @app.get("/api/microphone/status")
    async def reachy_microphone_status() -> dict[str, object]:
        microphone = require_reachy_microphone()
        return microphone_status(microphone)

    @app.post("/api/microphone/transcript")
    async def reachy_microphone_transcript() -> dict[str, object]:
        microphone = require_reachy_microphone()
        if engine.presentation.input_gated:
            microphone.cancel()
            return {"transcript": None, "confirmation_required": False, "microphone": microphone_status(microphone)}
        transcript = microphone.consume()
        return {
            "transcript": transcript.as_dict() if transcript else None,
            "confirmation_required": transcript is not None,
            "microphone": microphone_status(microphone),
        }

    def require_speech_gateway() -> SpeechGateway:
        if speech_gateway is None:
            raise HTTPException(status_code=409, detail="Streaming speech is not enabled")
        return speech_gateway

    def ready_for_streaming_answer() -> None:
        engine.require_presentation_finished()
        if engine.session is None or engine.session.question is None:
            raise RuntimeError("Streaming speech only listens for a scored question")

    @app.get("/api/speech/status")
    async def speech_status() -> dict[str, object]:
        gateway = require_speech_gateway()
        return {"enabled": True, **gateway.public_state()}

    @app.post("/api/speech/cancel")
    async def speech_cancel() -> dict[str, object]:
        gateway = require_speech_gateway()
        gateway.cancel()
        return gateway.public_state()

    @app.post("/api/speech/transcript")
    async def speech_transcript() -> dict[str, object]:
        """Same confirmation-required contract as /api/microphone/transcript; never scores."""
        gateway = require_speech_gateway()
        if engine.presentation.input_gated:
            gateway.cancel()
            return {"transcript": None, "confirmation_required": False, "speech": gateway.public_state()}
        transcript = gateway.consume_proposal()
        return {
            "transcript": transcript.as_dict() if transcript else None,
            "confirmation_required": transcript is not None,
            "speech": gateway.public_state(),
        }

    @app.post("/api/emulation/speaker/{action}")
    async def fake_speaker_control(action: str) -> dict[str, object]:
        if fake_speaker is None:
            raise HTTPException(status_code=409, detail="Fake Reachy speaker is not enabled")
        event = engine.presentation.active
        if event is None:
            raise HTTPException(status_code=409, detail="No presentation is active")
        presentation_action = "interrupt" if action == "stop" else action
        try:
            acknowledgement = engine.acknowledge_presentation(
                revision=event.revision,
                action=presentation_action,
                client_id="fake-reachy-speaker",
                detail=f"fake speaker {action}",
            )
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        publish_device_frame()
        return {
            "accepted": acknowledgement["accepted"],
            "presentation_acknowledgement": acknowledgement,
            "speaker": fake_speaker.snapshot(),
        }

    @app.post("/api/emulation/microphone/start")
    async def fake_microphone_start() -> dict[str, object]:
        if fake_microphone is None:
            raise HTTPException(status_code=409, detail="Fake Reachy microphone is not enabled")
        try:
            engine.require_presentation_finished()
            fake_microphone.start()
            return fake_microphone.snapshot()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/emulation/microphone/inject")
    async def fake_microphone_inject(payload: FakeTranscriptRequest) -> dict[str, object]:
        if fake_microphone is None:
            raise HTTPException(status_code=409, detail="Fake Reachy microphone is not enabled")
        try:
            transcript = fake_microphone.inject(fixture_id=payload.fixture_id, transcript=payload.transcript)
            return {"transcript": transcript.as_dict(), "confirmation_required": True, "microphone": fake_microphone.snapshot()}
        except (RuntimeError, SpeechToTextError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/emulation/microphone/transcript")
    async def fake_microphone_transcript() -> dict[str, object]:
        if fake_microphone is None:
            raise HTTPException(status_code=409, detail="Fake Reachy microphone is not enabled")
        transcript = fake_microphone.consume()
        return {"transcript": transcript.as_dict() if transcript else None, "confirmation_required": transcript is not None}

    @app.post("/api/emulation/microphone/cancel")
    async def fake_microphone_cancel() -> dict[str, object]:
        if fake_microphone is None:
            raise HTTPException(status_code=409, detail="Fake Reachy microphone is not enabled")
        fake_microphone.cancel()
        return fake_microphone.snapshot()

    @app.post("/api/emulation/asl/observe")
    async def simulated_asl_observe(payload: SimulatedASLRequest) -> dict[str, object]:
        if simulated_asl is None:
            raise HTTPException(status_code=409, detail="Simulated ASL input is not enabled")
        try:
            observation = simulated_asl.observe(
                SimulatedASLKind(payload.kind),
                candidate_letter=payload.candidate_letter,
                detail=payload.detail,
            )
            result = simulated_asl.snapshot()
            result["grading_effect"] = "none"
            result["manual_confirmation_required"] = True
            return result
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def apply_device_action(client_id: str, mode: DeviceMode, message: TouchActionMessage) -> dict[str, object]:
        cached = device_hub.cached_action(client_id, message.action_id)
        if cached is not None:
            return {**cached, "accepted": False, "duplicate": True}
        frame = publish_device_frame()
        result: dict[str, object] = {
            "protocol_version": PROTOCOL_VERSION,
            "type": "action_result",
            "action_id": message.action_id,
            "accepted": False,
            "duplicate": False,
            "stale": False,
            "revision": frame.revision,
            "error": None,
        }
        if mode is DeviceMode.DISPLAY_ONLY:
            result["error"] = "Display-only clients cannot send lesson actions"
        elif message.revision != frame.revision:
            result["stale"] = True
            result["error"] = "Action revision is stale"
        elif message.action not in frame.actions:
            result["error"] = "Action is not enabled for the displayed frame"
        else:
            try:
                if message.action is DeviceAction.CHOOSE_LESSON:
                    profile = database.get_active_profile()
                    curriculum = database.get_curriculum(profile.learner_id)
                    if message.lesson_type not in curriculum.enabled_lessons:
                        raise RuntimeError("That lesson is not enabled")
                    plan = curriculum.mixed_plan() if message.lesson_type == "mixed" else None
                    engine.start(profile.slug, message.lesson_type or "math", plan)
                elif message.action is DeviceAction.REPEAT:
                    engine.require_presentation_finished()
                    engine.repeat()
                elif message.action is DeviceAction.HINT:
                    engine.require_presentation_finished()
                    engine.hint()
                elif message.action is DeviceAction.SKIP:
                    engine.require_presentation_finished()
                    engine.skip()
                elif message.action is DeviceAction.CONTINUE:
                    engine.require_presentation_finished()
                    engine.continue_lesson()
                elif message.action is DeviceAction.CONFIRM_ASL:
                    engine.require_presentation_finished()
                    if engine.session is None or engine.session.asl_card is None:
                        raise RuntimeError("No ASL card is awaiting confirmation")
                    engine.confirm_asl_practice(engine.session.asl_card.activity_id)
                elif message.action is DeviceAction.STOP:
                    engine.stop()
                result["accepted"] = True
                result["revision"] = publish_device_frame().revision
            except (RuntimeError, ValueError) as exc:
                result["error"] = str(exc)[:160]
        device_hub.cache_action(client_id, message.action_id, result)
        return result

    def local_websocket(websocket: WebSocket) -> bool:
        """Loopback client (directly or through the tailnet reverse proxy) and a same-origin page."""
        client_host = websocket.client.host if websocket.client else ""
        if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            return False
        if not tailnet_identity_allowed(websocket.headers):
            return False
        origin = websocket.headers.get("origin")
        if not origin:
            return True
        origin_host = urlparse(origin).hostname
        if origin_host in {"127.0.0.1", "::1", "localhost", "testserver"}:
            return True
        served_hosts = {
            urlparse(f"//{websocket.headers.get(name, '')}").hostname
            for name in ("host", "x-forwarded-host")
        }
        served_hosts.discard(None)
        return bool(origin_host) and origin_host in served_hosts

    device_transport = DeviceTransportRuntime(
        hub=device_hub,
        frame_provider=publish_device_frame,
        action_handler=apply_device_action,
        heartbeat_seconds=resolved.device_heartbeat_seconds,
        ack_timeout_seconds=resolved.device_ack_timeout_seconds,
        retry_limit=resolved.device_retry_limit,
    )
    app.state.device_transport = device_transport

    @app.websocket("/api/speech/realtime")
    async def speech_realtime_websocket(websocket: WebSocket) -> None:
        if speech_gateway is None or not local_websocket(websocket):
            await reject_device_websocket(
                websocket,
                "speech_unavailable",
                "Streaming speech is not enabled on this listener",
            )
            return
        await serve_speech_websocket(
            websocket, speech_gateway, ready_for_answer=ready_for_streaming_answer
        )

    @app.websocket("/ws/device")
    async def device_websocket(websocket: WebSocket) -> None:
        if resolved.display_adapter != "emulator" or not local_websocket(websocket):
            await reject_device_websocket(
                websocket,
                "transport_unavailable",
                "Loopback device emulation is not enabled",
            )
            return
        await serve_device_websocket(websocket, device_transport)

    return app
