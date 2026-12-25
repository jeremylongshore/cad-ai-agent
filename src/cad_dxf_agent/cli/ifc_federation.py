"""Preview and confirm the alignment of two IFC4 models."""

from argparse import Namespace
from pathlib import Path

from ..bim.inventory import Matrix
from .ifc_inventory import publish_ifc


def add_federation_command(sub):
    command = sub.add_parser(
        "ifc-federate", help="Review IFC4 alignment and list bounding-box candidates (BIM extra)"
    )
    command.add_argument("reference", type=Path, help="Fixed IFC4 model")
    command.add_argument("moving", type=Path, help="IFC4 model to place in the reference frame")
    frame = command.add_mutually_exclusive_group()
    frame.add_argument("--shared-frame", action="store_true", help="Propose identical local frames")
    frame.add_argument(
        "--matrix",
        type=float,
        nargs=12,
        metavar="N",
        help="Moving to reference, three rows of four numbers, translations in metres",
    )
    command.add_argument("--confirm-alignment", help="Use the alignment ID from a reviewed preview")
    command.add_argument("--output", type=Path, help="Write a new JSON file instead of stdout")
    command.set_defaults(handler=run_ifc_federation)


def run_ifc_federation(args: Namespace) -> int:
    from ..bim.federation import IDENTITY, federate

    transform: Matrix | None = IDENTITY if args.shared_frame else None
    if args.matrix:
        a, b, c, tx, d, e, f, ty, g, h, i, tz = args.matrix
        transform = ((a, b, c, tx), (d, e, f, ty), (g, h, i, tz))
    return publish_ifc(
        args.output,
        lambda: federate(
            args.reference, args.moving, transform=transform, confirmation=args.confirm_alignment
        ),
    )
