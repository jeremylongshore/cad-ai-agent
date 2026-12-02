"""Publish drawing edits and exports after the writer has completed."""

import os
import shutil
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


@contextmanager
def staged_artifacts(output_dir: Path, *sources: Path) -> Iterator[Path]:
    """Prepare a flat set of revision artifacts before replacing individual files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output_dir) as directory:
        staging = Path(directory)
        yield staging
        publishing = output_dir / ".cad-revision-publishing"
        try:
            publishing.mkdir()
        except FileExistsError:
            raise FileExistsError(
                f"Revision publication already reserved in {output_dir}."
            ) from None
        try:
            _publish_artifacts(staging, output_dir, sources)
        finally:
            publishing.rmdir()


def _publish_artifacts(staging: Path, output_dir: Path, sources: tuple[Path, ...]) -> None:
    artifacts = list(staging.iterdir())
    for artifact in artifacts:
        target = output_dir / artifact.name
        check_save_path(target, *sources)
        if target.is_dir():
            raise IsADirectoryError(target)
    # A destination can be locked by a CAD editor even after all writers succeeded.
    # Keep its previous contents available until the last replacement succeeds.
    with TemporaryDirectory(dir=staging) as backups:
        published: list[tuple[Path, Path | None, os.stat_result]] = []
        try:
            for artifact in artifacts:
                target = output_dir / artifact.name
                check_save_path(target, *sources)
                previous = None
                if target.exists() or target.is_symlink():
                    previous = Path(backups) / target.name
                    if target.is_symlink():
                        previous.symlink_to(os.readlink(target))
                    else:
                        try:
                            os.link(target, previous)
                        except OSError:
                            shutil.copy2(target, previous)
                staged_stat = artifact.stat()
                check_save_path(target, *sources)
                os.replace(artifact, target)
                published.append((target, previous, staged_stat))
        except BaseException:
            # Roll back a failed or interrupted publication, then propagate the error.
            for target, previous, staged_stat in reversed(published):
                # Another publisher may already have replaced this file.
                if target.exists() and os.path.samestat(target.lstat(), staged_stat):
                    if previous is None:
                        target.unlink()
                    else:
                        os.replace(previous, target)
            raise
