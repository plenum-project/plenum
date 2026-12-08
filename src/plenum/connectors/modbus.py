"""Read a Modbus device from the Plenum host: the live value behind a point
being built, every way the same registers could be read, and a ping.

Modbus has no discovery: a device cannot say what registers it has, so its
points are built by hand (or by the agent from the maker's register list)
and checked against what the device answers right now. This module is that
check. Read-only — it sends function codes 1–4 and nothing else.

The wire is `modbus-tk` (`pip install 'plenum[modbus]'`). The node polls
with VOLTTRON's Modbus driver (`volttron-lib-modbus-driver`, pymodbus
underneath) — a different library, so `driver_point` below is the one place
a point's parameters are turned into that driver's, and the tests hold the
two decodings equal for every data type and byte/word order:

    table       coil | discrete_input | input_register | holding_register
    address     the register number sent on the wire (0-based)
    data_type   bool | int16 | uint16 | int32 | uint32 | float | int64 | uint64
                | int32m10k | int64m10k
    byte_order  big | little          order of the bytes across the whole value
    word_swap   registers reversed first
    scale       value × scale         (applied by Plenum's `sample` view: the
                                       driver publishes the unscaled value)

`int32m10k` and `int64m10k` are Schneider's MOD10000 ("INT32M10K",
"INT64M10K"): 2 or 4 registers, each holding four decimal digits (0–9999),
high register first, so the value is r0·10000^(n-1) + … + r(n-1). Energy totals
on Micrologic trip units and older PowerLogic meters use it. The node's
driver has no such type: it reads the same registers as a plain uint32 /
uint64 and Plenum's `sample` view turns that number into the MOD10000
value (migration 0049), so history keeps what the device sent. Only big
byte order; `word_swap` for a device that sends the low register first.
A register over 9999 is not MOD10000: the value is None, not a number.

A device is `modbus://host[:port]/unit` — the device itself, or the gateway
that fronts a serial line, with the unit (slave) id of the device on it.
"""

from __future__ import annotations

import math
import struct
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from plenum.connectors.base import Health

INSTALL_HINT = "modbus-tk is not installed: pip install 'plenum[modbus]'"

TABLES = ("coil", "discrete_input", "input_register", "holding_register")
BIT_TABLES = ("coil", "discrete_input")
# data type -> (struct code, registers it spans)
TYPES: dict[str, tuple[str, int]] = {
    "bool": ("?", 1),
    "int16": ("h", 1),
    "uint16": ("H", 1),
    "int32": ("i", 2),
    "uint32": ("I", 2),
    "float": ("f", 2),
    "int64": ("q", 4),
    "uint64": ("Q", 4),
    # MOD10000: read as the unsigned integer of the same width, then decoded
    "int32m10k": ("I", 2),
    "int64m10k": ("Q", 4),
}
M10K = {"int32m10k": 2, "int64m10k": 4}  # data type -> registers (words)
BYTE_ORDERS = ("big", "little")
# what a Modbus exception response means, for the operator
EXCEPTIONS = {
    1: "illegal function: the device does not have this table",
    2: "illegal address: no such register on this device",
    3: "illegal value",
    4: "device failure",
    6: "device busy",
    10: "gateway: path unavailable",
    11: "gateway: the device behind it did not respond (check the unit id)",
}


class ModbusReadError(Exception):
    """The device did not give the registers: no answer, refused, or an
    exception response (`code` is set, and the device is there)."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Target:
    host: str
    port: int = 502
    unit: int = 1

    @classmethod
    def parse(cls, address: str) -> Target:
        """'modbus://10.0.0.20:502/3', '10.0.0.20/3' or '10.0.0.20' (port 502, unit 1)."""
        a = address.strip()
        if "://" not in a:
            a = "modbus://" + a
        u = urlsplit(a)
        if u.scheme != "modbus" or not u.hostname:
            raise ValueError(f"not a Modbus address: {address!r} (want modbus://host:port/unit)")
        try:
            port = u.port or 502
            unit = int(u.path.strip("/") or 1)
        except ValueError:
            raise ValueError(
                f"not a Modbus address: {address!r} (port and unit are numbers)"
            ) from None
        if not 0 <= unit <= 255:
            raise ValueError(f"unit id {unit} is out of range (0–255)")
        return cls(u.hostname, port, unit)

    def uri(self) -> str:
        return f"modbus://{self.host}:{self.port}/{self.unit}"


def check_point(table: str, address: int, data_type: str, byte_order: str) -> list[str]:
    """What is wrong with a point's parameters, in the operator's words."""
    problems = []
    if table not in TABLES:
        problems.append(f"table must be one of {', '.join(TABLES)}")
    if data_type not in TYPES:
        problems.append(f"data type must be one of {', '.join(TYPES)}")
    if byte_order not in BYTE_ORDERS:
        problems.append("byte order must be big or little")
    if not 0 <= address <= 65535:
        problems.append("address must be 0–65535 (the register number on the wire)")
    if table in BIT_TABLES and data_type in TYPES and data_type != "bool":
        problems.append(f"a {table} is one bit: its data type is bool")
    if data_type in M10K and byte_order != "big":
        problems.append(
            f"{data_type} is four decimal digits a register: byte order is big "
            "(swap words for a device that sends the low register first)"
        )
    if table not in BIT_TABLES and data_type == "bool":
        problems.append(
            "bool is for coils and discrete inputs; a register is int16/uint16 or wider"
        )
    return problems


def decode(registers: list[int], data_type: str, byte_order: str = "big", word_swap: bool = False):
    """Registers as the device sent them -> one value, the way the node's
    driver parses it: `word_swap` reverses the registers first, `byte_order`
    is the order of the bytes across the whole value."""
    code, count = TYPES[data_type]
    if data_type == "bool":
        return bool(registers[0])
    regs = list(registers[:count])
    if len(regs) < count:
        raise ValueError(f"{data_type} needs {count} register(s), got {len(regs)}")
    if word_swap:
        regs.reverse()
    if data_type in M10K:
        return m10k(regs)
    buf = b"".join(struct.pack(">H", r & 0xFFFF) for r in regs)
    return struct.unpack((">" if byte_order == "big" else "<") + code, buf)[0]


def m10k(registers: list[int]) -> int | None:
    """MOD10000 registers, high first -> the value; None when a register is
    over 9999 (then they are not MOD10000)."""
    value = 0
    for r in registers:
        r &= 0xFFFF
        if r > 9999:
            return None
        value = value * 10000 + r
    return value


def m10k_from_raw(raw: int, words: int) -> int | None:
    """The node driver's unsigned integer of `words` registers -> the
    MOD10000 value, as the `sample` view decodes it."""
    return m10k([(raw >> (16 * i)) & 0xFFFF for i in reversed(range(words))])


# Plenum's names -> the node driver's (volttron-lib-modbus-driver 0.2)
DRIVER_TABLES = {
    "coil": "coil",
    "discrete_input": "discrete_input",
    "input_register": "input",
    "holding_register": "holding",
}
DRIVER_TYPES = {
    "bool": "bool",
    "int16": "int16",
    "uint16": "uint16",
    "int32": "int32",
    "uint32": "uint32",
    "float": "float32",
    "int64": "int64",
    "uint64": "uint64",
    # read raw; the `sample` view decodes MOD10000 (migration 0049)
    "int32m10k": "uint32",
    "int64m10k": "uint64",
}


def driver_point(
    table: str, data_type: str, byte_order: str = "big", word_swap: bool = False
) -> dict[str, str]:
    """A point's parameters as the node's Modbus driver takes them, so that
    it decodes the registers exactly as `decode` does.

    The driver has two switches: a `<` before the type swaps the two bytes of
    every register, and `word_order` little reverses the registers. Little
    byte order across a whole value is both at once, so the word order the
    driver needs is little when exactly one of `word_swap` and little byte
    order is set."""
    out = {"table": DRIVER_TABLES[table], "data_type": DRIVER_TYPES[data_type]}
    if data_type == "bool":
        return out
    little = byte_order == "little"
    if little:
        out["data_type"] = "<" + out["data_type"]
    out["word_order"] = "little" if word_swap != little else "big"
    return out


class Reader:
    """One TCP connection to a device (or gateway), for a few reads in a row."""

    def __init__(self, target: Target, timeout_s: float = 3.0):
        try:
            from modbus_tk import modbus_tcp
        except ImportError as exc:
            raise ImportError(INSTALL_HINT) from exc
        self.target = target
        self._master = modbus_tcp.TcpMaster(target.host, target.port, timeout_in_sec=timeout_s)

    def __enter__(self) -> Reader:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._master.close()
        except Exception:  # noqa: BLE001, S110 - closing a socket that never opened
            pass

    def read(self, table: str, address: int, count: int = 1) -> list[int]:
        """`count` registers (or bits) starting at `address`, as sent."""
        from modbus_tk import defines
        from modbus_tk.modbus import ModbusError, ModbusInvalidResponseError

        function = {
            "coil": defines.READ_COILS,
            "discrete_input": defines.READ_DISCRETE_INPUTS,
            "input_register": defines.READ_INPUT_REGISTERS,
            "holding_register": defines.READ_HOLDING_REGISTERS,
        }[table]
        try:
            return list(self._master.execute(self.target.unit, function, address, count))
        except ModbusError as exc:
            code = exc.get_exception_code()
            raise ModbusReadError(
                f"the device answered with exception {code} "
                f"({EXCEPTIONS.get(code, 'see the Modbus specification')})",
                code=code,
            ) from None
        except ModbusInvalidResponseError as exc:
            raise ModbusReadError(f"the answer was not valid Modbus: {exc}") from None
        except TimeoutError:
            raise ModbusReadError(
                f"no answer from {self.target.host}:{self.target.port} unit {self.target.unit} "
                "(the host is there; check the unit id)"
            ) from None
        except OSError as exc:
            raise ModbusReadError(
                f"could not reach {self.target.host}:{self.target.port}: {exc.strerror or exc}"
            ) from None


def _plausible(value) -> bool:
    """A float decoded from the wrong bytes is usually NaN, astronomically
    large or vanishingly small; a right one rarely is. None is a MOD10000
    reading of registers that are not MOD10000."""
    if value is None:
        return False
    if isinstance(value, float):
        return math.isfinite(value) and (value == 0 or 1e-6 < abs(value) < 1e12)
    return True


def interpretations(reader: Reader, table: str, address: int) -> list[dict]:
    """The registers at `address` — and at `address - 1`, for a register list
    that counts from 1 — read once and shown every common way, so the right
    reading can be picked by eye instead of found one guess at a time."""
    if table in BIT_TABLES:
        return []
    out: list[dict] = []
    for base in (address, address - 1):
        if base < 0:
            continue
        regs: list[int] = []
        for count in (4, 2, 1):  # four cover MOD10000-64; fewer if that is refused
            try:
                regs = reader.read(table, base, count)
                break
            except ModbusReadError:
                continue
        if not regs:
            continue
        for data_type in ("uint16", "int16"):
            for order in BYTE_ORDERS:
                out.append(_reading(base, regs, data_type, order, False))
        if len(regs) >= 2:
            for data_type in ("float", "int32", "uint32"):
                for order in BYTE_ORDERS:
                    for swap in (False, True):
                        out.append(_reading(base, regs, data_type, order, swap))
            for swap in (False, True):
                out.append(_reading(base, regs, "int32m10k", "big", swap))
        if len(regs) >= 4:
            for swap in (False, True):
                out.append(_reading(base, regs, "int64m10k", "big", swap))
    return out


def _reading(address: int, regs: list[int], data_type: str, order: str, swap: bool) -> dict:
    value = decode(regs, data_type, order, swap)
    return {
        "address": address,
        "data_type": data_type,
        "byte_order": order,
        "word_swap": swap,
        "value": value if not isinstance(value, float) or math.isfinite(value) else None,
        "plausible": _plausible(value),
    }


def read_point(
    reader: Reader,
    table: str,
    address: int,
    data_type: str,
    byte_order: str = "big",
    word_swap: bool = False,
    scale: float = 1.0,
) -> tuple[object, list[int]]:
    """-> (the value, the raw registers it was made from)."""
    raw = reader.read(table, address, TYPES[data_type][1])
    value = decode(raw, data_type, byte_order, word_swap)
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None, raw
    if data_type != "bool" and scale not in (1, 1.0):
        value = value * scale
    return value, raw


def ping_modbus(
    target: Target, probe: tuple[str, int] | None = None, timeout_s: float = 3.0
) -> Health:
    """Is the device there? One register is asked for — a point's own
    (`probe`: table, address) when the device has points, else holding
    register 0. Any Modbus answer proves the device is there, an exception
    response included: 'no such register' still came from the device. A
    gateway answering that the device behind it is silent is a failure."""
    table, address = probe or ("holding_register", 0)
    t0 = time.monotonic()
    try:
        with Reader(target, timeout_s) as reader:
            reader.read(table, address, 1)
    except ModbusReadError as exc:
        if exc.code is None or exc.code in (10, 11):
            return Health(False, str(exc))
        ms = round((time.monotonic() - t0) * 1000, 1)
        return Health(True, f"unit {target.unit} answered ({exc})", latency_ms=ms)
    ms = round((time.monotonic() - t0) * 1000, 1)
    return Health(True, f"unit {target.unit} answered", latency_ms=ms)
