"""Verify the installed Pillow came from the reviewed archive and supports CAD previews."""

import base64
import hashlib
import json
import re
from importlib.metadata import Distribution, distribution
from io import BytesIO
from pathlib import Path
from types import ModuleType


def verify_source(version: str, origin: dict, pin: str) -> None:
    # Development builds from different days can all report the same version.
    archive, marker, digest = pin.partition("#sha256=")
    match = re.fullmatch(
        r"https://github\.com/python-pillow/Pillow/archive/([0-9a-f]{40})\.tar\.gz", archive
    )
    if not match or not marker or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid pinned Pillow archive in requirements-pillow.txt.")

    # Existing pip environments recorded GitHub's direct download URL for these same bytes.
    legacy = f"https://codeload.github.com/python-pillow/Pillow/tar.gz/{match[1]}"
    if version != "13.1.0.dev0" or origin.get("url") not in (archive, legacy):
        raise ValueError("Expected the pinned Pillow ImageMath fix.")
    info = origin.get("archive_info")
    hashes = info.get("hashes") if isinstance(info, dict) else None
    if not isinstance(hashes, dict) or not hashes.get("sha256"):
        raise ValueError("The installer did not record the pinned Pillow source SHA-256.")
    if hashes["sha256"] != digest:
        raise ValueError("The installed source SHA-256 differs from the pinned Pillow archive.")


def verify_modules(dist: Distribution, *modules: ModuleType) -> None:
    """Catch stale imports and partially overwritten installations, including native libraries."""
    records = {str(entry): entry for entry in dist.files or ()}
    for module in modules:
        if not module.__file__:
            raise ValueError(f"Cannot locate {module.__name__}.")
        path = Path(module.__file__)
        record = records.get(f"PIL/{path.name}")
        if record is None or Path(record.locate()).resolve() != path.resolve():
            raise ValueError(f"{module.__name__} loaded from outside the verified installation.")
        digest = record.hash
        if digest is None or digest.mode != "sha256":
            raise ValueError(f"Missing installed SHA-256 for {module.__name__}.")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").digest()
        if base64.urlsafe_b64encode(actual).rstrip(b"=").decode("ascii") != digest.value:
            raise ValueError(f"{module.__name__} differs from its installation record.")


def main() -> None:
    path = Path(__file__).resolve().parents[1] / "web/backend/requirements-pillow.txt"
    (pin,) = (
        line.removeprefix("Pillow @ ")
        for line in path.read_text().splitlines()
        if line.startswith("Pillow @ ")
    )
    try:
        dist = distribution("Pillow")
        origin = json.loads(dist.read_text("direct_url.json") or "{}")
        if not isinstance(origin, dict):
            raise ValueError("Invalid Pillow source record.")
        verify_source(dist.version, origin, pin)

        import PIL

        version = getattr(PIL, "__version__", "unknown")
        if version != dist.version:
            raise ValueError(f"Imported Pillow {version}, expected {dist.version}.")
        from PIL import Image, ImageMath, JpegImagePlugin, PngImagePlugin, _imagingmath

        verify_modules(
            dist, PIL, Image, Image.core, ImageMath, _imagingmath, JpegImagePlugin, PngImagePlugin
        )
    except (ImportError, OSError, ValueError) as exc:
        raise SystemExit(
            f"Cannot verify Pillow. {exc}\n"
            "Check the active interpreter and remove stale PIL directories from PYTHONPATH.\n"
            "Prepare the native build dependencies in your active environment.\n"
            "If this uv environment has no pip, run uv pip install pip first.\n"
            "python -m pip install --force-reinstall --no-deps "
            "-r web/backend/requirements-pillow.txt\n"
            "python scripts/verify_pillow.py"
        ) from None

    for fmt in ("PNG", "JPEG"):
        stream = BytesIO()
        Image.new("RGB", (32, 16), "white").save(stream, fmt)
        stream.seek(0)
        with Image.open(stream) as reopened:
            reopened.load()
            if reopened.format != fmt or reopened.size != (32, 16):
                raise ValueError(f"{fmt} smoke check failed")
    sample = Image.new("I", (1, 1), 17)
    result = ImageMath.lambda_eval(
        lambda args: (args["image"] / 3) + (args["image"] % 3), image=sample
    )
    if result.getpixel((0, 0)) != 7:
        raise ValueError("Pillow ImageMath smoke check failed")
    print(f"Pillow {dist.version} verified against {pin}. PNG, JPEG and ImageMath passed.")


if __name__ == "__main__":
    main()
