"""JUCE ``ValueTreeSynchroniser`` change frames.

One HID message body is exactly one change frame. The first byte is the change
type:

==  ==================  =====================================
01  propertyChanged     path, name\\0, var
02  fullSync            ValueTree (the root)
03  childAdded          path, ci index, ValueTree subtree
04  childRemoved        path, ci index
05  childMoved          path, ci oldIndex, ci newIndex
06  propertyRemoved     path, name\\0
==  ==================  =====================================

``path`` is ``ci depth`` then ``depth`` child indexes from the root down. What
older tools call an "objID" is just ``path[0]``; ``01 01 01 01 1C`` is
``propertyChanged | depth 1 | index 28``.

All six types can be encoded so fixtures round-trip and the mock device can
reply. **The host only ever sends propertyChanged**; that rule is enforced by
the safety layer, which is the only code that builds outbound frames.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.errors import DecodeError
from rodecaster_duo_mcp.protocol.valuetree import Node, read_node, write_node

Path = tuple[int, ...]


class ChangeType(IntEnum):
    PROPERTY_CHANGED = 1
    FULL_SYNC = 2
    CHILD_ADDED = 3
    CHILD_REMOVED = 4
    CHILD_MOVED = 5
    PROPERTY_REMOVED = 6


@dataclass(frozen=True)
class PropertyChanged:
    path: Path
    name: str
    value: jv.Var


@dataclass(frozen=True)
class FullSync:
    root: Node


@dataclass(frozen=True)
class ChildAdded:
    path: Path
    index: int
    subtree: Node


@dataclass(frozen=True)
class ChildRemoved:
    path: Path
    index: int


@dataclass(frozen=True)
class ChildMoved:
    path: Path
    old_index: int
    new_index: int


@dataclass(frozen=True)
class PropertyRemoved:
    path: Path
    name: str


ChangeFrame = PropertyChanged | FullSync | ChildAdded | ChildRemoved | ChildMoved | PropertyRemoved


def is_structural(frame: ChangeFrame) -> bool:
    """True if the frame changes tree topology (and so invalidates every path)."""
    return isinstance(frame, FullSync | ChildAdded | ChildRemoved | ChildMoved)


def encode_path(path: Path) -> bytes:
    for p in path:
        if p < 0:
            raise ValueError(f"negative path index {p}")
    return jv.encode_compressed_int(len(path)) + b"".join(jv.encode_compressed_int(p) for p in path)


def encode_index(index: int) -> bytes:
    if index < 0:
        raise ValueError(f"negative child index {index}")
    return jv.encode_compressed_int(index)


def encode_change(frame: ChangeFrame) -> bytes:
    """Encode a change frame (the HID message body)."""
    match frame:
        case PropertyChanged(path, name, value):
            return (
                bytes([ChangeType.PROPERTY_CHANGED])
                + encode_path(path)
                + jv.encode_cstring(name)
                + jv.encode_var(value)
            )
        case FullSync(root):
            out = bytearray([ChangeType.FULL_SYNC])
            write_node(root, out)
            return bytes(out)
        case ChildAdded(path, index, subtree):
            out = bytearray([ChangeType.CHILD_ADDED])
            out += encode_path(path) + encode_index(index)
            write_node(subtree, out)
            return bytes(out)
        case ChildRemoved(path, index):
            return bytes([ChangeType.CHILD_REMOVED]) + encode_path(path) + encode_index(index)
        case ChildMoved(path, old, new):
            return (
                bytes([ChangeType.CHILD_MOVED])
                + encode_path(path)
                + encode_index(old)
                + encode_index(new)
            )
        case PropertyRemoved(path, name):
            return (
                bytes([ChangeType.PROPERTY_REMOVED]) + encode_path(path) + jv.encode_cstring(name)
            )


def _read_path(r: jv.Reader) -> Path:
    depth = r.index()
    if depth > r.remaining():
        raise DecodeError(f"path depth {depth} exceeds data")
    return tuple(r.index() for _ in range(depth))


def decode_change(data: bytes) -> ChangeFrame:
    """Decode one change frame. The whole body must be consumed."""
    r = jv.Reader(data)
    kind = r.u8()
    frame: ChangeFrame
    match kind:
        case ChangeType.PROPERTY_CHANGED:
            frame = PropertyChanged(_read_path(r), r.cstring(), r.var())
        case ChangeType.FULL_SYNC:
            frame = FullSync(read_node(r))
        case ChangeType.CHILD_ADDED:
            path = _read_path(r)
            index = r.index()
            frame = ChildAdded(path, index, read_node(r))
        case ChangeType.CHILD_REMOVED:
            frame = ChildRemoved(_read_path(r), r.index())
        case ChangeType.CHILD_MOVED:
            path = _read_path(r)
            old = r.index()
            frame = ChildMoved(path, old, r.index())
        case ChangeType.PROPERTY_REMOVED:
            frame = PropertyRemoved(_read_path(r), r.cstring())
        case _:
            raise DecodeError(f"unknown change type 0x{kind:02x}")
    if not r.at_end():
        raise DecodeError(f"{r.remaining()} trailing bytes after change frame")
    return frame
