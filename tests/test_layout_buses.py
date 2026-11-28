"""Issue #11: the bus count and the mute cascade come from the device's layout.

The number of buses per MIX source is read from the device (one MIXMINUSES
entry per output bus) instead of a pinned 13. Only counts seen on real
hardware are trusted for addressing (``KNOWN_BUS_COUNTS``): 13 on the Duo
1.7.4 / 1.7.7 and, per rodey's PROTOCOL.md, the Pro II 1.7.3. Any other count
disables MIX addressing, so a mute cascade declares nothing and a real write
fails verification instead of touching the wrong cells.

The Pro II shape below follows prior art (first MIX at 76, 19 sources); it is
not hardware-verified until P-H3 (#9). The Pro II-shaped tests also pass on the
pre-#11 code (13 is trusted either way); they are regression tests for a
non-Duo base, not tests of the change. The reported-count tests are new.
"""

from __future__ import annotations

from rodecaster_duo_mcp.domain.channels import BUS_HINTS
from rodecaster_duo_mcp.model.layout import KNOWN_BUS_COUNTS, discover_layout
from rodecaster_duo_mcp.model.tree import StateTree
from rodecaster_duo_mcp.protocol import juce_var as jv
from rodecaster_duo_mcp.protocol.valuetree import Node
from rodecaster_duo_mcp.safety.allowlist import find_entry

PRO2_FIRST_CHANNEL = 20
PRO2_FIRST_MIX = 76
PRO2_SOURCES = 19


def tree_with(*, buses: int, sources: int, first_mix: int, channels: int = 10) -> StateTree:
    """Filler, CHANNEL x channels (strip i has source i), MIXMINUSES x buses, filler, MIX."""
    kids = [Node("STREAMERXMIXPRESET") for _ in range(PRO2_FIRST_CHANNEL)]
    kids += [
        Node("CHANNEL", {"channelInputSource": jv.VInt(i), "channelOutputMute": jv.VBool(False)})
        for i in range(channels)
    ]
    kids += [Node("MIXMINUSES") for _ in range(buses)]
    kids += [Node("EFFECTS_PARAMETERS") for _ in range(first_mix - len(kids))]
    mix = {"mixMute": jv.VBool(False), "mixLink": jv.VBool(True)}
    kids += [Node("MIX", dict(mix)) for _ in range(sources * buses)]
    return StateTree(Node("Rodecaster", {}, kids))


def pro2_tree() -> StateTree:
    return tree_with(buses=13, sources=PRO2_SOURCES, first_mix=PRO2_FIRST_MIX)


def test_every_trusted_bus_count_has_a_label_for_each_bus() -> None:
    """#21 review: adding a count without labels would give buses 13+ no hint."""
    for count in KNOWN_BUS_COUNTS:
        assert count <= len(BUS_HINTS), count


def test_an_untrusted_count_is_still_reported() -> None:
    lay = discover_layout(tree_with(buses=15, sources=PRO2_SOURCES, first_mix=PRO2_FIRST_MIX))
    assert lay.reported_buses == 15
    assert not lay.mix_addressable and lay.mixes_per_source == 0


def test_a_trusted_count_is_reported_and_used() -> None:
    lay = discover_layout(pro2_tree())
    assert lay.reported_buses == lay.mixes_per_source == 13
    assert lay.mix_addressable


def test_pro2_shaped_layout_is_addressed_from_its_own_base() -> None:
    lay = discover_layout(pro2_tree())
    assert lay.first_channel == PRO2_FIRST_CHANNEL
    assert lay.first_mix == PRO2_FIRST_MIX
    assert lay.sources == PRO2_SOURCES
    assert lay.mixes_per_source == 13
    assert lay.mix_cell(0, 0) == (PRO2_FIRST_MIX,)
    assert lay.mix_cell(2, 5) == (PRO2_FIRST_MIX + 13 * 2 + 5,)


def test_pro2_shaped_mute_cascade_covers_the_whole_source_row() -> None:
    tree = pro2_tree()
    entry = find_entry("CHANNEL", "channelOutputMute")
    assert entry is not None
    strip = (PRO2_FIRST_CHANNEL + 3,)  # source 3
    expected = entry.verification.expected(tree, strip, jv.VBool(True))
    row = PRO2_FIRST_MIX + 13 * 3
    assert [path for path, _prop, _val in expected] == [(row + bus,) for bus in range(13)]
    assert {(prop, val) for _path, prop, val in expected} == {("mixMute", jv.VBool(True))}


def test_untrusted_bus_count_disables_mix_addressing_and_the_cascade() -> None:
    tree = tree_with(buses=12, sources=PRO2_SOURCES, first_mix=PRO2_FIRST_MIX)
    lay = discover_layout(tree)
    assert lay.first_mix is None and lay.sources == 0 and lay.mixes_per_source == 0
    entry = find_entry("CHANNEL", "channelOutputMute")
    assert entry is not None
    assert entry.verification.expected(tree, (PRO2_FIRST_CHANNEL,), jv.VBool(True)) == ()


def test_routing_on_an_unrecognised_layout_says_so() -> None:
    """#21 review: no "0 buses" note, no "0..-1" range, no "0*source" formula."""
    import pytest
    from mcp.server.mcpserver.exceptions import ToolError

    from rodecaster_duo_mcp import handlers

    tree = tree_with(buses=12, sources=PRO2_SOURCES, first_mix=PRO2_FIRST_MIX)
    out = handlers._routing(tree, None, None)
    assert out.rows == [] and "not recognised" in out.note and "12 buses" in out.note
    assert "0 buses" not in out.note
    with pytest.raises(ToolError) as info:
        handlers._routing(tree, None, 0)
    assert "not recognised" in str(info.value) and "0..-1" not in str(info.value)
