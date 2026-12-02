"""Publish drawing edits and exports after the writer has completed."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def check_save_path(output: Path, *inputs: Path | None) -> None:
    for source in inputs:
        if source is None:
            continue
        if output.resolve() == source.resolve() or (
            output.exists() and source.exists() and output.samefile(source)
        ):
            raise ValueError("The output file must differ from the open drawing.")


@contextmanager
def staged_save(
    output: Path, suffix: str, *inputs: Path | None, overwrite: bool = False
) -> Iterator[Path]:
    """Replace an existing output only after writing succeeds.

    By default a destination created concurrently wins. Writers with overwrite
    semantics use atomic replacement even if the destination appears during save.
    """
    check_save_path(output, *inputs)
    existed = output.exists()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / ("drawing" + suffix)
        yield staged
        if not staged.is_file() or staged.stat().st_size == 0:
            raise ValueError("The export did not produce a drawing.")
        check_save_path(output, *inputs)
        if overwrite or existed:
            os.replace(staged, output)
        else:
            os.link(staged, output)
