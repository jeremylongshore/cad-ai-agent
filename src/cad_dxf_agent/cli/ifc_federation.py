"""Preview and confirm the alignment of two IFC4 models."""

from argparse import Namespace
from pathlib import Path

from ..bim.inventory import Matrix
from .ifc_inventory import publish_ifc


def add_federation_command(sub):
    command = sub.add_parser(
        "ifc-federate", help="Review IFC4 alignment and list bounding-box candidates (BIM extra)"
    )
    add_frame(command)
    command.set_defaults(handler=run_ifc_federation)
    solids = sub.add_parser(
        "ifc-clashes",
        help="Check reviewed IFC4 solids for overlap and clearance (BIM solids extra)",
    )
    add_frame(solids)
    solids.add_argument("--clearance-m", type=float, default=0.0, help="Required gap in metres")
    solids.add_argument("--contact-m", type=float, default=1e-6, help="Contact tolerance in metres")
    solids.add_argument("--touch-policy", choices=("flag", "allow"), default="flag")
    solids.add_argument(
        "--classes",
        nargs=2,
        metavar=("CLASS_A", "CLASS_B"),
        help="Unordered pair of exact IFC classes",
    )
    solids.set_defaults(handler=run_ifc_solids)


def add_frame(command):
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


def alignment(args: Namespace) -> Matrix | None:
    from ..bim.federation import IDENTITY

    transform: Matrix | None = IDENTITY if args.shared_frame else None
    if args.matrix:
        a, b, c, tx, d, e, f, ty, g, h, i, tz = args.matrix
        transform = ((a, b, c, tx), (d, e, f, ty), (g, h, i, tz))
    return transform


def run_ifc_solids(args: Namespace) -> int:
    from ..bim.solids import Policy, check_solids

    return publish_ifc(
        args.output,
        lambda: check_solids(
            args.reference,
            args.moving,
            transform=alignment(args),
            confirmation=args.confirm_alignment,
            policy=Policy(
                clearance_m=args.clearance_m,
                contact_m=args.contact_m,
                touch_policy=args.touch_policy,
                classes=tuple(args.classes) if args.classes else None,
            ),
        ),
    )


def run_ifc_federation(args: Namespace) -> int:
    from ..bim.federation import federate

    return publish_ifc(
        args.output,
        lambda: federate(
            args.reference,
            args.moving,
            transform=alignment(args),
            confirmation=args.confirm_alignment,
        ),
    )
