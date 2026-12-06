"""Exercise the CLI error contract on an upstream drawing with malformed entity data."""

import pytest

from cad_dxf_agent.cli.analyze import main


def test_invalid_viewport_reports_a_drawing_error(gds_blocks_dxf, capsys):
    with pytest.raises(SystemExit) as error:
        main(["health", str(gds_blocks_dxf), "--json"])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "unable to read DXF" in output.err
    assert not output.out
