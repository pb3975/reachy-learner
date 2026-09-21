from __future__ import annotations

from abc import ABC, abstractmethod

from .protocol import DeviceFrame


class DisplayPort(ABC):
    """Transport-independent destination for one complete child-device frame."""

    @abstractmethod
    def render(self, frame: DeviceFrame) -> None:
        raise NotImplementedError
