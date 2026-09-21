from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from ipaddress import IPv4Address, ip_address
from pathlib import Path
import stat

from reachy_learning.speech.voice import VoiceProfile


@dataclass(frozen=True, slots=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8042
    database_path: Path = Path("data/reachy_learning.db")
    robot_adapter: str = "mock"
    # None gives every session its own derived seed. Setting
    # REACHY_BUDDY_RANDOM_SEED pins every session to one question order, which
    # is only useful for reproducing a report.
    random_seed: int | None = None
    stt_adapter: str = "disabled"
    whisper_binary: str = "whisper-cli"
    whisper_model_path: Path = Path("data/models/ggml-base.en.bin")
    stt_threads: int = 4
    hailo_python: str = "python3"
    voice_profile: VoiceProfile = VoiceProfile()
    presentation_watchdog_seconds: float = 20.0
    display_adapter: str = "disabled"
    speech_output_adapter: str = "browser"
    microphone_adapter: str = "browser"
    asl_input_adapter: str = "manual"
    device_heartbeat_seconds: float = 2.0
    device_stale_seconds: float = 6.0
    device_ack_timeout_seconds: float = 0.75
    device_retry_limit: int = 3
    device_reconnect_base_seconds: float = 0.25
    device_reconnect_max_seconds: float = 4.0
    physical_gateway_enabled: bool = False
    physical_gateway_host: str = ""
    physical_gateway_port: int = 8443
    physical_gateway_certificate: Path = Path(".local/device-secrets/gateway.crt")
    physical_gateway_private_key: Path = Path(".local/device-secrets/gateway.key")
    physical_gateway_credentials: Path = Path(".local/device-secrets/devices.json")
    reachy_daemon_port: int = 8000
    reachy_motion_duration_seconds: float = 0.6
    reachy_motion_scale: float = 1.0
    reachy_motion_profile: str = "default"
    tts_engine: str = "piper"
    tts_voice_path: Path = Path("data/models/tts/en_US-libritts_r-medium.onnx")
    tts_speaker_id: int | None = None
    voice_cache_root: Path | None = None
    voice_cache_voice: str = ""
    sound_cues: str = "off"
    audio_device_description: str = "Reachy Mini Audio"
    microphone_max_seconds: float = 8.0
    microphone_stt: str = "file"
    speech_provider: str = "disabled"
    muse_api_key: str = field(default="", repr=False)
    muse_url: str = "wss://api.meta.ai/v1/asr/realtime"
    muse_mode: str = "endpointing"
    tailnet_allowed_logins: tuple[str, ...] = ()
    # Voice-first turn loop (all off by default; tap mode keeps the previous behaviour).
    auto_listen: str = "off"
    voice_confirmation: str = "tap"
    voice_confidence_threshold: float = 0.8
    answer_interpreter: str = "rules"
    muse_spark_url: str = "https://api.meta.ai/v1/chat/completions"
    muse_spark_model: str = "muse-spark-1.3"
    interpreter_timeout_seconds: float = 2.0
    # Audio-board watchdog: soft-reboot a halted XMOS DSP by itself while audio is idle.
    audio_board_watchdog: str = "off"
    audio_board_watchdog_interval_seconds: float = 60.0
    # Presence (all off by default): recorded moves at lesson moments, idle
    # life between them, and app-side face tracking through the head arbiter.
    moves: str = "off"
    moves_root: Path | None = None
    moves_moments: tuple[str, ...] = ("question", "correct", "incorrect", "hint", "break", "celebrate", "summary", "prompt")
    idle_life: str = "off"
    face_tracking: str = "off"
    face_model_path: Path = Path("data/models/face_detection_yunet_2026may.onnx")
    face_camera_id: str = "Reachy_Mini_Camera"
    face_camera_mode: str = "yuyv"
    face_tracking_rate_hz: float = 5.0
    face_tracking_weight: float = 1.0
    # Restart the Reachy daemon's user unit by itself when it reports a motor
    # communication error (it never recovers on its own).
    daemon_watchdog: str = "off"

    def __post_init__(self) -> None:
        if self.host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Reachy Learning Buddy must remain loopback-only")
        choices = {
            "robot_adapter": (self.robot_adapter, {"mock", "mujoco", "reachy"}),
            "stt_adapter": (self.stt_adapter, {"disabled", "whisper_cpp", "hailo"}),
            "display_adapter": (self.display_adapter, {"disabled", "emulator"}),
            "speech_output_adapter": (self.speech_output_adapter, {"browser", "fake", "reachy"}),
            "microphone_adapter": (self.microphone_adapter, {"browser", "fake", "reachy"}),
            "tts_engine": (self.tts_engine, {"piper", "fake"}),
            "asl_input_adapter": (self.asl_input_adapter, {"manual", "simulated"}),
            "speech_provider": (self.speech_provider, {"disabled", "mock", "muse"}),
            "microphone_stt": (self.microphone_stt, {"file", "stream"}),
            "sound_cues": (self.sound_cues, {"off", "on"}),
            "moves": (self.moves, {"off", "on"}),
            "idle_life": (self.idle_life, {"off", "on"}),
            "face_tracking": (self.face_tracking, {"off", "on"}),
            "face_camera_mode": (self.face_camera_mode, {"yuyv", "mjpeg"}),
            "daemon_watchdog": (self.daemon_watchdog, {"off", "on"}),
            "muse_mode": (self.muse_mode, {"push_to_talk", "endpointing", "diarization"}),
            "reachy_motion_profile": (self.reachy_motion_profile, {"default", "expressive"}),
            "auto_listen": (self.auto_listen, {"off", "on"}),
            "voice_confirmation": (self.voice_confirmation, {"tap", "voice"}),
            "answer_interpreter": (self.answer_interpreter, {"rules", "muse_spark"}),
            "audio_board_watchdog": (self.audio_board_watchdog, {"off", "on"}),
        }
        for name, (value, allowed) in choices.items():
            if value not in allowed:
                raise ValueError(f"Invalid {name}: {value}")
        positive = {
            "presentation_watchdog_seconds": self.presentation_watchdog_seconds,
            "device_heartbeat_seconds": self.device_heartbeat_seconds,
            "device_stale_seconds": self.device_stale_seconds,
            "device_ack_timeout_seconds": self.device_ack_timeout_seconds,
            "device_reconnect_base_seconds": self.device_reconnect_base_seconds,
            "device_reconnect_max_seconds": self.device_reconnect_max_seconds,
        }
        for name, value in positive.items():
            if isinstance(value, bool) or not 0.05 <= float(value) <= 300.0:
                raise ValueError(f"{name} must be between 0.05 and 300 seconds")
        if self.device_stale_seconds <= self.device_heartbeat_seconds:
            raise ValueError("device_stale_seconds must exceed device_heartbeat_seconds")
        if self.device_reconnect_max_seconds < self.device_reconnect_base_seconds:
            raise ValueError("device_reconnect_max_seconds must not be below the base")
        if isinstance(self.device_retry_limit, bool) or not 0 <= self.device_retry_limit <= 10:
            raise ValueError("device_retry_limit must be between 0 and 10")
        if isinstance(self.physical_gateway_port, bool) or not 1 <= self.physical_gateway_port <= 65535:
            raise ValueError("physical_gateway_port must be between 1 and 65535")
        if self.physical_gateway_enabled:
            self._validate_private_gateway()
        self._validate_physical_reachy()
        self._validate_muse()
        self._validate_tailnet()
        self._validate_voice_turns()
        self._validate_presence()

    def _validate_presence(self) -> None:
        if not isinstance(self.moves_moments, tuple) or len(self.moves_moments) > 9:
            raise ValueError("moves_moments must be a tuple of at most 9 lesson moments")
        allowed = {"question", "correct", "incorrect", "hint", "break", "celebrate", "summary", "prompt", "idle"}
        for moment in self.moves_moments:
            if moment not in allowed:
                raise ValueError(f"Unknown move moment: {moment}")
        if self.moves == "on":
            if self.moves_root is None or not (self.moves_root / "index.json").is_file():
                raise ValueError("REACHY_BUDDY_MOVES=on requires REACHY_BUDDY_MOVES_ROOT/index.json")
        if isinstance(self.face_tracking_rate_hz, bool) or not 0.5 <= float(self.face_tracking_rate_hz) <= 5.0:
            raise ValueError("face_tracking_rate_hz must be between 0.5 and 5 updates per second")
        if isinstance(self.face_tracking_weight, bool) or not 0.0 < float(self.face_tracking_weight) <= 1.0:
            raise ValueError("face_tracking_weight must be between 0 and 1")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", self.face_camera_id):
            raise ValueError("face_camera_id must be a short USB identity fragment")
        if self.face_tracking == "on" and not self.face_model_path.is_file():
            raise ValueError("REACHY_BUDDY_FACE_TRACKING=on requires the shipped YuNet model at REACHY_BUDDY_FACE_MODEL")

    def _validate_voice_turns(self) -> None:
        if isinstance(self.voice_confidence_threshold, bool) or not 0.0 <= float(self.voice_confidence_threshold) <= 1.0:
            raise ValueError("voice_confidence_threshold must be between 0 and 1")
        if isinstance(self.interpreter_timeout_seconds, bool) or not 0.5 <= float(self.interpreter_timeout_seconds) <= 10.0:
            raise ValueError("interpreter_timeout_seconds must be between 0.5 and 10 seconds")
        if isinstance(self.audio_board_watchdog_interval_seconds, bool) or not 5.0 <= float(self.audio_board_watchdog_interval_seconds) <= 3600.0:
            raise ValueError("audio_board_watchdog_interval_seconds must be between 5 and 3600 seconds")
        if not self.muse_spark_url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("muse_spark_url must be an https:// endpoint (loopback http:// is allowed for tests)")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", self.muse_spark_model) or "contributor" in self.muse_spark_model:
            raise ValueError("muse_spark_model must be a short non-contributor model id")
        if self.answer_interpreter == "muse_spark":
            key = self.muse_api_key
            if not key or any(char.isspace() for char in key) or len(key) > 512:
                raise ValueError("REACHY_BUDDY_ANSWER_INTERPRETER=muse_spark requires REACHY_BUDDY_MUSE_API_KEY (or MODEL_API_KEY)")

    def _validate_tailnet(self) -> None:
        if not isinstance(self.tailnet_allowed_logins, tuple) or len(self.tailnet_allowed_logins) > 16:
            raise ValueError("tailnet_allowed_logins must be a tuple of at most 16 logins")
        for login in self.tailnet_allowed_logins:
            if not isinstance(login, str) or not re.fullmatch(r"[A-Za-z0-9._%+@-]{3,254}", login):
                raise ValueError("tailnet_allowed_logins entries must be short login identifiers")

    def _validate_muse(self) -> None:
        if self.microphone_stt == "stream" and self.speech_provider == "disabled":
            raise ValueError("REACHY_BUDDY_MICROPHONE_STT=stream requires a streaming speech provider")
        if not (self.muse_url.startswith("wss://") or self.muse_url.startswith("ws://127.0.0.1")
                or self.muse_url.startswith("ws://localhost")):
            raise ValueError("muse_url must be a wss:// endpoint (loopback ws:// is allowed for tests)")
        if self.speech_provider == "muse":
            key = self.muse_api_key
            if not key or any(char.isspace() for char in key) or len(key) > 512:
                raise ValueError(
                    "REACHY_BUDDY_SPEECH_PROVIDER=muse requires REACHY_BUDDY_MUSE_API_KEY (or MODEL_API_KEY)"
                )

    def _validate_physical_reachy(self) -> None:
        if isinstance(self.reachy_daemon_port, bool) or not 1 <= self.reachy_daemon_port <= 65535:
            raise ValueError("reachy_daemon_port must be between 1 and 65535")
        if isinstance(self.reachy_motion_duration_seconds, bool) or not (
            0.2 <= float(self.reachy_motion_duration_seconds) <= 3.0
        ):
            raise ValueError("reachy_motion_duration_seconds must be between 0.2 and 3 seconds")
        if isinstance(self.reachy_motion_scale, bool) or not 0.0 <= float(self.reachy_motion_scale) <= 1.0:
            raise ValueError("reachy_motion_scale must be between 0 and 1")
        if isinstance(self.microphone_max_seconds, bool) or not 1.0 <= float(self.microphone_max_seconds) <= 12.0:
            raise ValueError("microphone_max_seconds must be between 1 and 12 seconds")
        if self.tts_speaker_id is not None and (
            isinstance(self.tts_speaker_id, bool) or not 0 <= self.tts_speaker_id <= 10_000
        ):
            raise ValueError("tts_speaker_id must be a small non-negative integer")
        description = self.audio_device_description.strip()
        if not 1 <= len(description) <= 64 or any(char in description for char in "\n\r\t"):
            raise ValueError("audio_device_description must be a short device description")
        if self.speech_output_adapter == "reachy" and self.tts_engine == "piper":
            if not self.tts_voice_path.is_file():
                raise ValueError(f"tts_voice_path does not exist: {self.tts_voice_path}")
        if self.voice_cache_voice and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", self.voice_cache_voice):
            raise ValueError("voice_cache_voice must be a short lowercase slug")
        if self.voice_cache_voice and self.voice_cache_root is None:
            raise ValueError("voice_cache_voice requires voice_cache_root")
        if self.voice_cache_root is not None and self.voice_cache_voice:
            index = self.voice_cache_root / self.voice_cache_voice / "index.json"
            if not index.is_file():
                raise ValueError(f"voice cache index does not exist for voice {self.voice_cache_voice}")
        if self.sound_cues == "on":
            if self.voice_cache_root is None or not (self.voice_cache_root / "cues" / "index.json").is_file():
                raise ValueError("sound_cues=on requires <voice_cache_root>/cues/index.json")

    def _validate_private_gateway(self) -> None:
        try:
            address = ip_address(self.physical_gateway_host)
        except ValueError as exc:
            raise ValueError(
                "physical_gateway_host must be an explicit private IPv4 address"
            ) from exc
        private_ranges = (
            (IPv4Address("10.0.0.0"), IPv4Address("10.255.255.255")),
            (IPv4Address("172.16.0.0"), IPv4Address("172.31.255.255")),
            (IPv4Address("192.168.0.0"), IPv4Address("192.168.255.255")),
            (IPv4Address("100.64.0.0"), IPv4Address("100.127.255.255")),
        )
        if not isinstance(address, IPv4Address) or not any(
            lower <= address <= upper for lower, upper in private_ranges
        ):
            raise ValueError(
                "physical_gateway_host must be an explicit RFC1918 or RFC6598 IPv4 address"
            )
        required_files = {
            "physical_gateway_certificate": self.physical_gateway_certificate,
            "physical_gateway_private_key": self.physical_gateway_private_key,
            "physical_gateway_credentials": self.physical_gateway_credentials,
        }
        for name, path in required_files.items():
            if not path.is_file():
                raise ValueError(f"{name} does not exist: {path}")
        for name, path in (
            ("physical_gateway_private_key", self.physical_gateway_private_key),
            ("physical_gateway_credentials", self.physical_gateway_credentials),
        ):
            if stat.S_IMODE(path.stat().st_mode) & 0o077:
                raise ValueError(f"{name} must not be group/world accessible")

    @classmethod
    def from_environment(cls) -> "Settings":
        defaults = cls()

        def environment_bool(name: str, default: bool) -> bool:
            raw = os.getenv(name, "true" if default else "false").strip().lower()
            if raw not in {"true", "false"}:
                raise ValueError(f"{name} must be true or false")
            return raw == "true"

        def optional_int(name: str, default: int | None) -> int | None:
            raw = os.getenv(name)
            if raw is None or not raw.strip():
                return default
            return int(raw)

        return cls(
            host=os.getenv("REACHY_BUDDY_HOST", defaults.host),
            port=int(os.getenv("REACHY_BUDDY_PORT", str(defaults.port))),
            database_path=Path(
                os.getenv("REACHY_BUDDY_DATABASE", str(defaults.database_path))
            ),
            robot_adapter=os.getenv("REACHY_BUDDY_ROBOT", defaults.robot_adapter),
            random_seed=optional_int("REACHY_BUDDY_RANDOM_SEED", defaults.random_seed),
            stt_adapter=os.getenv("REACHY_BUDDY_STT", defaults.stt_adapter),
            whisper_binary=os.getenv(
                "REACHY_BUDDY_WHISPER_BINARY", defaults.whisper_binary
            ),
            whisper_model_path=Path(
                os.getenv(
                    "REACHY_BUDDY_WHISPER_MODEL",
                    str(defaults.whisper_model_path),
                )
            ),
            stt_threads=int(
                os.getenv("REACHY_BUDDY_STT_THREADS", str(defaults.stt_threads))
            ),
            hailo_python=os.getenv(
                "REACHY_BUDDY_HAILO_PYTHON", defaults.hailo_python
            ),
            voice_profile=VoiceProfile(
                profile_id=os.getenv(
                    "REACHY_BUDDY_VOICE_PROFILE_ID",
                    defaults.voice_profile.profile_id,
                ),
                locale=os.getenv(
                    "REACHY_BUDDY_VOICE_LOCALE", defaults.voice_profile.locale
                ),
                preferred_voice_name=os.getenv("REACHY_BUDDY_VOICE_NAME") or None,
                rate=float(
                    os.getenv(
                        "REACHY_BUDDY_VOICE_RATE", str(defaults.voice_profile.rate)
                    )
                ),
                pitch=float(
                    os.getenv(
                        "REACHY_BUDDY_VOICE_PITCH", str(defaults.voice_profile.pitch)
                    )
                ),
                volume=float(
                    os.getenv(
                        "REACHY_BUDDY_VOICE_VOLUME", str(defaults.voice_profile.volume)
                    )
                ),
            ),
            presentation_watchdog_seconds=float(
                os.getenv(
                    "REACHY_BUDDY_PRESENTATION_WATCHDOG_SECONDS",
                    str(defaults.presentation_watchdog_seconds),
                )
            ),
            display_adapter=os.getenv("REACHY_BUDDY_DISPLAY", defaults.display_adapter),
            speech_output_adapter=os.getenv(
                "REACHY_BUDDY_SPEECH_OUTPUT", defaults.speech_output_adapter
            ),
            microphone_adapter=os.getenv(
                "REACHY_BUDDY_MICROPHONE", defaults.microphone_adapter
            ),
            asl_input_adapter=os.getenv(
                "REACHY_BUDDY_ASL_INPUT", defaults.asl_input_adapter
            ),
            device_heartbeat_seconds=float(os.getenv(
                "REACHY_BUDDY_DEVICE_HEARTBEAT_SECONDS", str(defaults.device_heartbeat_seconds)
            )),
            device_stale_seconds=float(os.getenv(
                "REACHY_BUDDY_DEVICE_STALE_SECONDS", str(defaults.device_stale_seconds)
            )),
            device_ack_timeout_seconds=float(os.getenv(
                "REACHY_BUDDY_DEVICE_ACK_TIMEOUT_SECONDS", str(defaults.device_ack_timeout_seconds)
            )),
            device_retry_limit=int(os.getenv(
                "REACHY_BUDDY_DEVICE_RETRY_LIMIT", str(defaults.device_retry_limit)
            )),
            device_reconnect_base_seconds=float(os.getenv(
                "REACHY_BUDDY_DEVICE_RECONNECT_BASE_SECONDS", str(defaults.device_reconnect_base_seconds)
            )),
            device_reconnect_max_seconds=float(os.getenv(
                "REACHY_BUDDY_DEVICE_RECONNECT_MAX_SECONDS", str(defaults.device_reconnect_max_seconds)
            )),
            physical_gateway_enabled=environment_bool(
                "REACHY_BUDDY_PHYSICAL_GATEWAY_ENABLED",
                defaults.physical_gateway_enabled,
            ),
            physical_gateway_host=os.getenv(
                "REACHY_BUDDY_PHYSICAL_GATEWAY_HOST",
                defaults.physical_gateway_host,
            ),
            physical_gateway_port=int(os.getenv(
                "REACHY_BUDDY_PHYSICAL_GATEWAY_PORT",
                str(defaults.physical_gateway_port),
            )),
            physical_gateway_certificate=Path(os.getenv(
                "REACHY_BUDDY_PHYSICAL_GATEWAY_CERTIFICATE",
                str(defaults.physical_gateway_certificate),
            )),
            physical_gateway_private_key=Path(os.getenv(
                "REACHY_BUDDY_PHYSICAL_GATEWAY_PRIVATE_KEY",
                str(defaults.physical_gateway_private_key),
            )),
            physical_gateway_credentials=Path(os.getenv(
                "REACHY_BUDDY_PHYSICAL_GATEWAY_CREDENTIALS",
                str(defaults.physical_gateway_credentials),
            )),
            reachy_daemon_port=int(os.getenv(
                "REACHY_BUDDY_REACHY_DAEMON_PORT", str(defaults.reachy_daemon_port)
            )),
            reachy_motion_duration_seconds=float(os.getenv(
                "REACHY_BUDDY_REACHY_MOTION_DURATION_SECONDS",
                str(defaults.reachy_motion_duration_seconds),
            )),
            reachy_motion_scale=float(os.getenv(
                "REACHY_BUDDY_REACHY_MOTION_SCALE", str(defaults.reachy_motion_scale)
            )),
            reachy_motion_profile=os.getenv(
                "REACHY_BUDDY_MOTION_PROFILE", defaults.reachy_motion_profile
            ),
            tts_engine=os.getenv("REACHY_BUDDY_TTS_ENGINE", defaults.tts_engine),
            tts_voice_path=Path(os.getenv(
                "REACHY_BUDDY_TTS_VOICE", str(defaults.tts_voice_path)
            )),
            tts_speaker_id=(
                int(os.environ["REACHY_BUDDY_TTS_SPEAKER_ID"])
                if os.getenv("REACHY_BUDDY_TTS_SPEAKER_ID", "").strip()
                else defaults.tts_speaker_id
            ),
            voice_cache_root=(
                Path(os.environ["REACHY_BUDDY_VOICE_CACHE_ROOT"])
                if os.getenv("REACHY_BUDDY_VOICE_CACHE_ROOT", "").strip()
                else defaults.voice_cache_root
            ),
            voice_cache_voice=os.getenv("REACHY_BUDDY_VOICE_CACHE_VOICE", defaults.voice_cache_voice).strip(),
            sound_cues=os.getenv("REACHY_BUDDY_SOUND_CUES", defaults.sound_cues),
            audio_device_description=os.getenv(
                "REACHY_BUDDY_AUDIO_DEVICE", defaults.audio_device_description
            ),
            microphone_max_seconds=float(os.getenv(
                "REACHY_BUDDY_MICROPHONE_MAX_SECONDS", str(defaults.microphone_max_seconds)
            )),
            speech_provider=os.getenv("REACHY_BUDDY_SPEECH_PROVIDER", defaults.speech_provider),
            microphone_stt=os.getenv("REACHY_BUDDY_MICROPHONE_STT", defaults.microphone_stt),
            muse_api_key=os.getenv("REACHY_BUDDY_MUSE_API_KEY") or os.getenv("MODEL_API_KEY") or "",
            muse_url=os.getenv("REACHY_BUDDY_MUSE_URL", defaults.muse_url),
            muse_mode=os.getenv("REACHY_BUDDY_MUSE_MODE", defaults.muse_mode),
            tailnet_allowed_logins=tuple(
                item.strip().casefold()
                for item in os.getenv("REACHY_BUDDY_TAILNET_ALLOWED_LOGINS", "").split(",")
                if item.strip()
            ),
            auto_listen=os.getenv("REACHY_BUDDY_AUTO_LISTEN", defaults.auto_listen),
            voice_confirmation=os.getenv("REACHY_BUDDY_VOICE_CONFIRMATION", defaults.voice_confirmation),
            voice_confidence_threshold=float(os.getenv(
                "REACHY_BUDDY_VOICE_CONFIDENCE_THRESHOLD", str(defaults.voice_confidence_threshold)
            )),
            answer_interpreter=os.getenv("REACHY_BUDDY_ANSWER_INTERPRETER", defaults.answer_interpreter),
            muse_spark_url=os.getenv("REACHY_BUDDY_MUSE_SPARK_URL", defaults.muse_spark_url),
            muse_spark_model=os.getenv("REACHY_BUDDY_MUSE_SPARK_MODEL", defaults.muse_spark_model),
            interpreter_timeout_seconds=float(os.getenv(
                "REACHY_BUDDY_INTERPRETER_TIMEOUT_SECONDS", str(defaults.interpreter_timeout_seconds)
            )),
            audio_board_watchdog=os.getenv("REACHY_BUDDY_AUDIO_BOARD_WATCHDOG", defaults.audio_board_watchdog),
            moves=os.getenv("REACHY_BUDDY_MOVES", defaults.moves),
            moves_root=(
                Path(os.environ["REACHY_BUDDY_MOVES_ROOT"])
                if os.getenv("REACHY_BUDDY_MOVES_ROOT", "").strip()
                else defaults.moves_root
            ),
            moves_moments=tuple(
                item.strip()
                for item in os.getenv("REACHY_BUDDY_MOVES_MOMENTS", ",".join(defaults.moves_moments)).split(",")
                if item.strip()
            ),
            idle_life=os.getenv("REACHY_BUDDY_IDLE_LIFE", defaults.idle_life),
            face_tracking=os.getenv("REACHY_BUDDY_FACE_TRACKING", defaults.face_tracking),
            face_model_path=Path(os.getenv("REACHY_BUDDY_FACE_MODEL", str(defaults.face_model_path))),
            face_camera_id=os.getenv("REACHY_BUDDY_FACE_CAMERA_ID", defaults.face_camera_id),
            face_camera_mode=os.getenv("REACHY_BUDDY_FACE_CAMERA_MODE", defaults.face_camera_mode),
            face_tracking_rate_hz=float(os.getenv("REACHY_BUDDY_FACE_TRACKING_RATE_HZ", str(defaults.face_tracking_rate_hz))),
            face_tracking_weight=float(os.getenv("REACHY_BUDDY_FACE_TRACKING_WEIGHT", str(defaults.face_tracking_weight))),
            daemon_watchdog=os.getenv("REACHY_BUDDY_DAEMON_WATCHDOG", defaults.daemon_watchdog),
            audio_board_watchdog_interval_seconds=float(os.getenv(
                "REACHY_BUDDY_AUDIO_BOARD_WATCHDOG_INTERVAL_SECONDS", str(defaults.audio_board_watchdog_interval_seconds)
            )),
        )
