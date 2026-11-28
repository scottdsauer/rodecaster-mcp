"""Shared hypothesis strategies for codec tests."""

from __future__ import annotations

from hypothesis import strategies as st

from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node

_NAME_ALPHABET = st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00")

names = st.text(alphabet=_NAME_ALPHABET, max_size=12)

_I32 = st.integers(min_value=-(2**31), max_value=2**31 - 1)
_I64 = st.integers(min_value=-(2**63), max_value=2**63 - 1)

_KNOWN_MARKERS = {int(m) for m in jv.Marker}

scalar_vars: st.SearchStrategy[jv.Var] = st.one_of(
    _I32.map(jv.VInt),
    st.booleans().map(jv.VBool),
    st.integers(min_value=0, max_value=2**64 - 1).map(jv.VDouble),
    names.map(jv.VString),
    _I64.map(jv.VInt64),
    st.binary(max_size=16).map(jv.VBinary),
    st.booleans().map(lambda e: jv.VUndefined(empty_frame=e)),
    st.tuples(
        st.integers(min_value=0, max_value=255).filter(lambda m: m not in _KNOWN_MARKERS),
        st.binary(max_size=8),
    ).map(lambda t: jv.VUnknown(t[0], t[1])),
)


def vars_() -> st.SearchStrategy[jv.Var]:
    return st.recursive(
        scalar_vars,
        lambda inner: st.lists(inner, max_size=4).map(lambda xs: jv.VArray(tuple(xs))),
        max_leaves=10,
    )


def _node(children: st.SearchStrategy[list[Node]]) -> st.SearchStrategy[Node]:
    return st.builds(
        Node,
        type=names,
        properties=st.dictionaries(names, vars_(), max_size=4),
        children=children,
    )


nodes: st.SearchStrategy[Node] = st.recursive(
    _node(st.just([])),
    lambda inner: _node(st.lists(inner, max_size=3)),
    max_leaves=12,
)

paths = st.lists(st.integers(min_value=0, max_value=2**32 - 1), max_size=4).map(tuple)
