"""Verify the installed Pillow came from the reviewed archive and supports CAD previews."""

import json
from importlib.metadata import distribution
from io import BytesIO
from pathlib import Path


def verify_source(version: str, origin: dict, pin: str) -> None:
    # Development builds from different days can all report the same version.
    archive, marker, digest = pin.partition("#sha256=")
    hashes = origin.get("archive_info", {}).get("hashes", {})
    if (
        version != "13.1.0.dev0"
        or not marker
        or len(digest) != 64
        or archive != origin.get("url")
        or hashes.get("sha256") != digest
    ):
        raise ValueError("Expected the pinned Pillow ImageMath fix. Check requirements-pillow.txt.")


def main() -> None:
    path = Path(__file__).resolve().parents[1] / "web/backend/requirements-pillow.txt"
    (pin,) = (
        line.removeprefix("Pillow @ ")
        for line in path.read_text().splitlines()
        if line.startswith("Pillow @ ")
    )
    dist = distribution("Pillow")
    verify_source(dist.version, json.loads(dist.read_text("direct_url.json") or "{}"), pin)

    from PIL import Image, ImageMath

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
