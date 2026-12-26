"""Exercise the configured DWG writer and workstation importer as the current user."""

from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from ezdxf.addons import odafc

from cad_dxf_agent.core.converter import convert_to_dxf


def main() -> None:
    drawing = ezdxf.new("R2018", units=ezdxf.units.MM)
    drawing.layers.new("Survey").lock()
    start, end = (3, 5, 0), (17, 11, 0)
    line = drawing.modelspace().add_line(start, end, dxfattribs={"layer": "Survey"})
    with TemporaryDirectory() as directory:
        target = Path(directory) / "reference.dwg"
        odafc.export_dwg(drawing, target)
        with target.open("rb") as stream:
            if stream.read(6) != b"AC1032":
                raise RuntimeError("Expected an R2018 DWG from the configured converter.")
        result = convert_to_dxf(target, output_dir=directory)
        if not result.success:
            raise RuntimeError(result.error)
        reopened = ezdxf.readfile(result.output_path)
        native = reopened.entitydb.get(line.dxf.handle)
        if (
            reopened.units != drawing.units
            or len(reopened.modelspace()) != 1
            or native is None
            or native.dxftype() != "LINE"
            or native.dxf.layer != "Survey"
            or native.dxf.start != start
            or native.dxf.end != end
            or not reopened.layers.get("Survey").is_locked()
        ):
            raise RuntimeError("The DWG round trip changed the reference line, units or layer.")
    print("DWG round trip passed with millimeter units and the locked survey line intact.")


if __name__ == "__main__":
    main()
