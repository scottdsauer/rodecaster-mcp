"""The shipped simulator console: fixtures, first-run links and the mute cascade (#117)."""

from __future__ import annotations

from rodecaster_mcp.model.capabilities import DeviceModel, detect_model
from rodecaster_mcp.model.layout import discover_layout
from rodecaster_mcp.model.tree import StateTree
from rodecaster_mcp.protocol import change as ch
from rodecaster_mcp.protocol import juce_var as jv
from rodecaster_mcp.simulator import SimModel, SimulatedDevice
from rodecaster_mcp.simulator.console import DATA_DIR, DUO_SOURCES, base_root, mute_cascade
from rodecaster_mcp.transport import SimulatedDevice as ReExported
from tests import fixture_data as fx


def test_shipped_fixtures_match_repo_fixtures() -> None:
    assert (DATA_DIR / "duo-fw1.7.7.frame").read_bytes() == fx.duo177_raw()
    assert (DATA_DIR / "pro2-fw1.8.0.frame").read_bytes() == fx.pro2_180_raw()


def test_reexport_is_same_class() -> None:
    assert ReExported is SimulatedDevice


def test_base_root_detects_model_and_links_first_run() -> None:
    cases = ((SimModel.DUO, DeviceModel.DUO, "1.7.7"), (SimModel.PRO2, DeviceModel.PRO2, "1.8.0"))
    for model, expected, fw in cases:
        root = base_root(model)
        ident = detect_model(root)
        assert (ident.model, ident.firmware) == (expected, fw)
        lay = discover_layout(StateTree(root))
        start, length = lay.mix_runs[0]
        for i in range(start, start + length):
            assert root.children[i].properties["mixLink"] == jv.VBool(True), (model, i)


def test_base_root_is_a_fresh_copy() -> None:
    a = base_root(SimModel.DUO)
    a.children[0].properties["x"] = jv.VBool(True)
    assert "x" not in base_root(SimModel.DUO).children[0].properties


def _cascade_cells(model: SimModel) -> tuple[jv.Var, list[jv.Var]]:
    root = base_root(model)
    lay = discover_layout(StateTree(root))
    assert lay.first_channel is not None
    strip = lay.first_channel
    src = root.children[strip].properties["channelInputSource"]
    assert isinstance(src, jv.VInt)
    mute_cascade(ch.PropertyChanged((strip,), "channelOutputMute", jv.VBool(True)), root)
    cells = [lay.mix_cell(src.value, b) for b in range(lay.mixes_per_source)]
    assert len(cells) == 13
    return root.children[strip].properties["channelOutputMute"], [
        root.children[p[0]].properties["mixMute"] for p in cells
    ]


def test_mute_cascade_follows_linked_cells() -> None:
    for model in SimModel:
        _, cells = _cascade_cells(model)
        assert all(v == jv.VBool(True) for v in cells), model


def test_mute_cascade_ignores_other_properties() -> None:
    root = base_root(SimModel.DUO)
    before = root.copy()
    mute_cascade(ch.PropertyChanged((0,), "hpfOn", jv.VBool(True)), root)
    assert root == before


def test_each_strip_has_its_own_source() -> None:
    for model in SimModel:
        root = base_root(model)
        lay = discover_layout(StateTree(root))
        strips = [i for start, n in lay.channel_runs for i in range(start, start + n)]
        codes = [root.children[i].properties["channelInputSource"] for i in strips]
        if model is SimModel.DUO:  # the real assignment (H7); 9 strips, 10 nodes in all runs
            expected = [*DUO_SOURCES, *[-1] * (len(strips) - len(DUO_SOURCES))]
        else:  # one per strip, every run (review)
            expected = list(range(len(strips)))
        assert codes == [jv.VInt(i) for i in expected], model


def test_simulator_bounds_its_recordings() -> None:
    from rodecaster_mcp.simulator import SimModel as M
    from rodecaster_mcp.simulator import simulator_factory
    from rodecaster_mcp.simulator.factory import KEEP

    t = simulator_factory(M.DUO)()
    assert t.device is not None
    for _ in range(KEEP + 10):
        t.writes.append(b"x")
        t.device.received.append(ch.PropertyChanged((0,), "x", jv.VBool(True)))
    assert len(t.writes) == KEEP and len(t.device.received) == KEEP
