"""Bounded audio ports for the physical Reachy speaker and microphone."""

from .ports import (
    AudioCaptureError,
    AudioCapturePort,
    AudioClip,
    AudioPlaybackError,
    AudioPlaybackPort,
    AudioStreamPort,
    AudioTurnLock,
    TextToSpeechError,
    TextToSpeechPort,
)

__all__ = [
    "AudioCaptureError",
    "AudioCapturePort",
    "AudioClip",
    "AudioPlaybackError",
    "AudioPlaybackPort",
    "AudioStreamPort",
    "AudioTurnLock",
    "TextToSpeechError",
    "TextToSpeechPort",
]
