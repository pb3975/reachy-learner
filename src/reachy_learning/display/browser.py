from __future__ import annotations

from .base import DisplayPort
from .protocol import DeviceFrame


class BrowserChildDisplay(DisplayPort):
    def __init__(self) -> None:
        self.latest_frame: DeviceFrame | None = None

    def render(self, frame: DeviceFrame) -> None:
        self.latest_frame = frame
