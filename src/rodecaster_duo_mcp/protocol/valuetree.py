"""JUCE ``ValueTree`` binary streams (``ValueTree::writeToStream``).

Layout of one node::

    type\\0 | ci numProps | numProps x (name\\0 var) | ci numChildren | children...

Property order is preserved (Python dicts keep insertion order), so encoding a
decoded tree reproduces the original bytes. JUCE's ``NamedValueSet`` cannot
hold duplicate names, so a duplicate is treated as corrupt input.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.errors import DecodeError


@dataclass(eq=True, repr=False)
class Node:
    """One ValueTree node: its type name, ordered properties and children."""

    type: str
    properties: dict[str, jv.Var] = field(default_factory=dict)
    children: list[Node] = field(default_factory=list)

    def get(self, name: str) -> jv.Var | None:
        return self.properties.get(name)

    def copy(self) -> Node:
        """A deep copy (vars are immutable, so this is cheap enough)."""
        return copy.deepcopy(self)

    def __repr__(self) -> str:
        return f"Node({self.type!r}, {len(self.properties)} props, {len(self.children)} children)"


def write_node(node: Node, out: bytearray) -> None:
    """Append the stream encoding of ``node`` (iteratively; trees can be deep)."""
    stack: list[Node] = [node]
    while stack:
        n = stack.pop()
        out += jv.encode_cstring(n.type)
        out += jv.encode_compressed_int(len(n.properties))
        for name, value in n.properties.items():
            out += jv.encode_cstring(name)
            out += jv.encode_var(value)
        out += jv.encode_compressed_int(len(n.children))
        stack.extend(reversed(n.children))


def encode_node(node: Node) -> bytes:
    out = bytearray()
    write_node(node, out)
    return bytes(out)


MAX_DEPTH = 64
"""Deeper trees are refused as corrupt (the Duo tree is 3 levels deep)."""


def read_node(reader: jv.Reader, _depth: int = 0) -> Node:
    """Read one node (and its subtree) from ``reader``."""
    if _depth > MAX_DEPTH:
        raise DecodeError(f"tree deeper than {MAX_DEPTH} levels")
    node_type = reader.cstring()
    props: dict[str, jv.Var] = {}
    for _ in range(reader.index()):
        name = reader.cstring()
        if name in props:
            raise DecodeError(f"duplicate property {name!r} on node {node_type!r}")
        props[name] = reader.var()
    count = reader.index()
    if count > reader.remaining():
        # Every child needs at least 3 bytes; this just stops absurd counts early.
        raise DecodeError(f"node {node_type!r} declares {count} children, data too short")
    children = [read_node(reader, _depth + 1) for _ in range(count)]
    return Node(node_type, props, children)


def decode_node(data: bytes) -> Node:
    """Decode exactly one node; trailing bytes are an error."""
    reader = jv.Reader(data)
    node = read_node(reader)
    if not reader.at_end():
        raise DecodeError(f"{reader.remaining()} trailing bytes after node")
    return node
