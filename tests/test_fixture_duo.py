"""Codec contract against the real (sanitized) Duo FW 1.7.4 full sync."""

from __future__ import annotations

import pytest

from rodecaster_duo_mcp.protocol import change as ch
from rodecaster_duo_mcp.protocol import hid_framing as hf
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol import tcp_frame
from rodecaster_duo_mcp.protocol.errors import DecodeError
from rodecaster_duo_mcp.protocol.valuetree import Node
from tests import fixture_data as fx


def _root() -> Node:
    frame = ch.decode_change(fx.full_sync_body())
    assert isinstance(frame, ch.FullSync)
    return frame.root


def _size(node: Node) -> tuple[int, int]:
    nodes, props = 1, len(node.properties)
    for child in node.children:
        n, p = _size(child)
        nodes, props = nodes + n, props + p
    return nodes, props


def test_sha256_matches_manifest() -> None:
    assert fx.sha256() == fx.manifest()["sha256"]
    assert len(fx.raw_frame()) == 156_199


def test_manifest_provenance() -> None:
    m = fx.manifest()
    assert (m["model"], m["firmware"], m["transport"]) == ("duo", "1.7.4", "tcp-bridge")


def test_body_shape() -> None:
    body = fx.full_sync_body()
    assert len(body) == 156_191
    assert body[0] == ch.ChangeType.FULL_SYNC
    assert body[1:12] == b"Rodecaster\x00"


def test_node_and_property_counts() -> None:
    m = fx.manifest()
    assert _size(_root()) == (m["expected_nodes"], m["expected_properties"]) == (870, 6923)


def test_root_has_702_children() -> None:
    root = _root()
    assert root.type == "Rodecaster"
    assert len(root.children) == 702
    assert root.children[0].type == "PHYSICALINTERFACE"


def test_byte_exact_round_trip() -> None:
    root = _root()
    body = ch.encode_change(ch.FullSync(root))
    assert body == fx.full_sync_body()
    assert tcp_frame.encode_tcp_frame(body) == fx.raw_frame()


def test_bools_decode_juce_way() -> None:
    # Every bool in the fixture is a canonical 02/03 marker, never VUnknown.
    def walk(n: Node) -> list[jv.Var]:
        out = list(n.properties.values())
        for c in n.children:
            out += walk(c)
        return out

    values = walk(_root())
    assert any(isinstance(v, jv.VBool) for v in values)
    assert not [v for v in values if isinstance(v, jv.VUnknown)]


def test_hid_rechunk_reassembles_to_the_same_body() -> None:
    # Synthetic: the fixture is a TCP capture; we re-chunk it into report-4s.
    body = fx.full_sync_body()
    reports = hf.fragment_as_device(body)
    assert len(reports) == 613
    r = hf.Reassembler()
    out: list[hf.Inbound] = []
    for rep in reports:
        out += r.push(rep)
    assert out == [hf.Message(body)]


@pytest.mark.parametrize("cut", [1, 100, 156_000, 156_190])
def test_truncated_full_sync_is_rejected(cut: int) -> None:
    with pytest.raises(DecodeError):
        ch.decode_change(fx.full_sync_body()[:cut])
