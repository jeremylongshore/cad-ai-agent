"""Generate the miniature steel drawing set used by all three review clients."""

from io import StringIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import ezdxf
from ezdxf import units, xref


def drawing():
    return ezdxf.new("R2018", units=units.MM)


def write(bundle, path, doc):
    stream = StringIO()
    doc.write(stream)
    bundle.writestr(ZipInfo(path), stream.getvalue().encode(), compress_type=ZIP_DEFLATED)


def build(path, *, broken, end=6, editable=False):
    with ZipFile(path, "x") as bundle:
        site = drawing()
        xref.attach(
            site,
            block_name="Frame",
            filename=r"discipline\frame.dxf",
            insert=(100, 200),
            rotation=90,
            scale=2,
        )
        xref.attach(site, block_name="Rail", filename="steel/rail.dxf", insert=(15, 18))
        xref.attach(site, block_name="Survey", filename="survey/rail.dxf", overlay=True)
        if editable:
            site.modelspace().add_line((1, 4), (7, 4))
            write(bundle, "unused.dxf", drawing())
            bundle.writestr(ZipInfo("office.txt"), b"Do not include")
        if broken:
            xref.attach(site, block_name="Self", filename="./SITE.DXF")
            xref.attach(site, block_name="Old", filename=r"C:\Issued\survey.dxf")
            xref.attach(site, block_name="Absent", filename="lost/rail.dxf")
        write(bundle, "site.dxf", site)

        frame = drawing()
        frame.header["$INSBASE"] = (10, 20, 0)
        beam = xref.attach(frame, block_name="Steel", filename="../steel/rail.dxf", insert=(13, 25))
        beam.dxf.xscale = -1
        xref.attach(frame, block_name="Background", filename="../survey/rail.dxf", overlay=True)
        write(bundle, "discipline/frame.dxf", frame)

        rail = drawing()
        rail.header["$INSBASE"] = (2, 3, 0)
        rail.modelspace().add_line((2, 3), (end, 3))
        if broken:
            xref.attach(rail, block_name="Back", filename="../site.dxf")
        write(bundle, "steel/rail.dxf", rail)

        survey = drawing()
        survey.layers.add("Survey").lock()
        survey.modelspace().add_line((10, 20), (30, 40), dxfattribs={"layer": "Survey"})
        write(bundle, "survey/rail.dxf", survey)


def build_combined(site, output):
    """Add nested steel, a locked survey and one linked dimension to a local issue sheet."""
    from tests.fixtures.revision.dimensions.build_sheet import associate

    doc = ezdxf.readfile(Path(__file__).parents[1] / "title_blocks/sheets.dxf")
    doc.dimstyles.new("Shop", dxfattribs={"dimdec": 2, "dimlfac": 1.0, "dimlunit": 2})
    style = doc.dimstyles.get("Shop")
    for k in (
        "dimasz",
        "dimexo",
        "dimexe",
        "dimtxt",
        "dimgap",
        "dimtad",
        "dimclrd",
        "dimclre",
        "dimclrt",
    ):
        setattr(style.dxf, k, getattr(style.dxf, k))
    dim = doc.modelspace().add_linear_dim(base=(0, 10), p1=(0, 0), p2=(75, 0), dimstyle="Shop")
    dim.render()
    associate(doc, dim.dimension, doc.entitydb["84"])
    xref.attach(
        doc,
        block_name="Frame",
        filename="discipline/frame.dxf",
        insert=(100, 200),
        rotation=90,
        scale=2,
    )
    xref.attach(doc, block_name="Rail", filename="steel/rail.dxf", insert=(15, 18))
    xref.attach(doc, block_name="Survey", filename="survey/rail.dxf", overlay=True)
    with ZipFile(site) as z, ZipFile(output, "x") as out:
        write(out, "host.dxf", doc)
        for name in ["discipline/frame.dxf", "steel/rail.dxf", "survey/rail.dxf"]:
            out.writestr(z.getinfo(name), z.read(name))


if __name__ == "__main__":
    ezdxf.options.write_fixed_meta_data_for_testing = True
    build(Path("circular.zip"), broken=True)
    build(Path("repaired.zip"), broken=False)
    build(Path("extended.zip"), broken=False, end=8)
    build(Path("project.zip"), broken=False, editable=True)
    build_combined(Path("project.zip"), Path("combined.zip"))
