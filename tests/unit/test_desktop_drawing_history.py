from importlib.resources import files

import pytest
from ezdxf.lldxf.const import DXFError
from pyproj import CRS

from cad_dxf_agent.ui.drawing_history import DrawingHistory


def test_history_is_immutable_and_truncates_redo(tmp_path):
    office = files("cad_dxf_agent").joinpath("examples", "office")
    issued, revised = [tmp_path / name for name in ("issued.dxf", "addendum.dxf")]
    issued.write_bytes(office.joinpath(issued.name).read_bytes())
    revised.write_bytes(office.joinpath(revised.name).read_bytes())
    projection = CRS.from_proj4("+proj=utm +zone=16 +datum=WGS84 +units=ft +type=crs")
    issued.with_suffix(".prj").write_text(projection.to_wkt())
    history = DrawingHistory(max_edits=2)
    try:
        initial = history.record(issued)
        original = history.path
        first = original.read_bytes()
        assert initial.crs is not None
        assert history.record(revised).crs == initial.crs
        previous = history.path
        issued.write_bytes(b"externally replaced")
        assert history.select(-1).entity_count == 6 and history.path.read_bytes() == first
        with pytest.raises((DXFError, OSError, ValueError), match="DXF|drawing|file"):
            history.record(issued)
        assert history.path == original and history.can_redo
        assert history.record(revised).entity_count == 8
        assert not previous.exists() and not history.can_redo
        history.record(revised)
        history.record(revised)
        assert not original.exists()
        history.select(-1)
        history.select(-1)
        assert not history.can_undo
        retained = history.path
    finally:
        history.close()
    assert not retained.exists()
    assert issued.read_bytes() == b"externally replaced"
