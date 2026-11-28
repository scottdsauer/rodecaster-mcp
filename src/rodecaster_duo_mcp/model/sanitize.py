"""Structural sanitizer: keep a tree's shape, drop every value.

Used to turn a real full sync into a fixture that is safe to publish. The
result keeps node types, property names, property order, var *types* and the
tree shape; every value is replaced by a type-preserving neutral value:

======================  ===================
int / int64             0
bool                    false
double                  0.0
string                  ``""``
binary                  empty
array                   empty
undefined / void        unchanged (it has no value)
======================  ===================

Only :data:`PRESERVED` survives: the model and firmware constants that layout
and model detection need, as in Yeradon's fixture. Neither is unit-specific.
An unknown var type is refused rather than guessed at.

A full sync carries secrets (the Wi-Fi password, SIP and Icecast credentials)
and identity (SSID, IP addresses, serials, UUIDs, usernames). Redaction by name
(:mod:`.redaction`) is for live exports; a committed fixture goes through this
module instead, so nothing depends on the redaction list being complete.
"""

from __future__ import annotations

from typing import Final

from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node

PRESERVED: Final[frozenset[tuple[str, str]]] = frozenset(
    {("SYSTEM", "boardType"), ("SYSTEM", "systemFirmwareVersion")}
)
"""(node type, property) pairs whose values are kept: model and firmware only."""


def neutral(value: jv.Var) -> jv.Var:
    """The neutral value of the same var type."""
    match value:
        case jv.VInt():
            return jv.VInt(0)
        case jv.VBool():
            return jv.VBool(False)
        case jv.VDouble():
            return jv.VDouble.of(0.0)
        case jv.VString():
            return jv.VString("")
        case jv.VInt64():
            return jv.VInt64(0)
        case jv.VBinary():
            return jv.VBinary(b"")
        case jv.VArray():
            return jv.VArray(())
        case jv.VUndefined():
            return value
    raise ValueError(f"refusing to sanitize an unknown var type: {jv.type_name(value)}")


def sanitize_structure(node: Node) -> Node:
    """A copy of ``node`` with every value neutral except :data:`PRESERVED`."""
    props = {
        name: value if (node.type, name) in PRESERVED else neutral(value)
        for name, value in node.properties.items()
    }
    return Node(node.type, props, [sanitize_structure(c) for c in node.children])


def leftover_values(
    node: Node, path: tuple[int, ...] = ()
) -> list[tuple[tuple[int, ...], str, str]]:
    """(path, node type, property) of every value that is not neutral."""
    out = [
        (path, node.type, name)
        for name, value in node.properties.items()
        if (node.type, name) not in PRESERVED and value != neutral(value)
    ]
    for i, child in enumerate(node.children):
        out += leftover_values(child, (*path, i))
    return out


def is_sanitized(node: Node) -> bool:
    return not leftover_values(node)
