"""CAN message definitions: an OOP codec layer (Message ABC + concrete messages)."""
from __future__ import annotations

import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import IntFlag
from typing import ClassVar, Dict, Optional, Tuple, Type

from .can_bus import CanFrame


class FaultFlag(IntFlag):
    NONE = 0
    SENSOR_TIMEOUT = 1
    SENSOR_RANGE = 2


class Message(ABC):
    """Template-method base: subclasses describe fields, the base does pack/unpack."""

    ARBITRATION_ID: ClassVar[int]
    _STRUCT: ClassVar[struct.Struct]

    @abstractmethod
    def _to_fields(self) -> Tuple: ...

    @classmethod
    @abstractmethod
    def _from_fields(cls, fields: Tuple) -> "Message": ...

    def encode(self) -> bytes:
        return self._STRUCT.pack(*self._to_fields())

    @classmethod
    def decode(cls, data: bytes) -> "Message":
        if len(data) != cls._STRUCT.size:
            raise ValueError(f"{cls.__name__}: expected {cls._STRUCT.size} bytes, got {len(data)}")
        return cls._from_fields(cls._STRUCT.unpack(data))

    def to_frame(self) -> CanFrame:
        return CanFrame(self.ARBITRATION_ID, self.encode())


@dataclass(frozen=True)
class HvacCommand(Message):
    """Bench -> ECU. Temperatures are int16 in 0.1 degC."""
    ARBITRATION_ID: ClassVar[int] = 0x100
    _STRUCT: ClassVar[struct.Struct] = struct.Struct("<hBB")

    target_temp_c: float
    fan_level: int = 2          # 0..5
    ac_enable: bool = True

    def _to_fields(self):
        return (round(self.target_temp_c * 10), self.fan_level, int(self.ac_enable))

    @classmethod
    def _from_fields(cls, f):
        return cls(f[0] / 10.0, f[1], bool(f[2]))


@dataclass(frozen=True)
class CabinTemperature(Message):
    """Bench (sensor emulation) -> ECU."""
    ARBITRATION_ID: ClassVar[int] = 0x200
    _STRUCT: ClassVar[struct.Struct] = struct.Struct("<h")

    temp_c: float

    def _to_fields(self):
        return (round(self.temp_c * 10),)

    @classmethod
    def _from_fields(cls, f):
        return cls(f[0] / 10.0)


@dataclass(frozen=True)
class HvacStatus(Message):
    """ECU -> bench (actuator outputs + diagnostics)."""
    ARBITRATION_ID: ClassVar[int] = 0x300
    _STRUCT: ClassVar[struct.Struct] = struct.Struct("<BBBB")

    heater_duty: int
    cooling_duty: int
    fan_speed: int
    fault_flags: int

    def _to_fields(self):
        return (self.heater_duty, self.cooling_duty, self.fan_speed, self.fault_flags)

    @classmethod
    def _from_fields(cls, f):
        return cls(*f)


_REGISTRY: Dict[int, Type[Message]] = {
    cls.ARBITRATION_ID: cls for cls in (HvacCommand, CabinTemperature, HvacStatus)
}


def decode_frame(frame: CanFrame) -> Optional[Message]:
    """Return a typed message, or None for unknown IDs / malformed payloads."""
    cls = _REGISTRY.get(frame.arbitration_id)
    if cls is None:
        return None
    try:
        return cls.decode(frame.data)
    except (ValueError, struct.error):
        return None
