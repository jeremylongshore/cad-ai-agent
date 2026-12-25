"""Installation guidance for optional image support. Keep the base CLI offline."""

from typing import Literal


def image_setup(extra: Literal["convert", "draw"]) -> str:
    return (
        f"For cad-dxf-agent[{extra}], follow the patched image setup in README.md. "
        "From the source directory after preparing the build dependencies, run "
        f'python -m pip install -r web/backend/requirements-pillow.txt ".[{extra}]" '
        "then run python scripts/verify_pillow.py."
    )
