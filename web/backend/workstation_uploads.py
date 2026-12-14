"""Stage bounded workstation uploads with their original drawing filenames."""

from pathlib import Path

from fastapi import HTTPException, UploadFile

MAX_UPLOAD_SIZE = 25 * 1024 * 1024


def save_source(
    source: UploadFile, directory: Path, max_size: int, *, pdf_only: bool = False
) -> Path:
    name = (source.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if pdf_only and Path(name).suffix.lower() != ".pdf":
        raise HTTPException(422, "Choose an original PDF for each revision.")
    if Path(name).suffix.lower() not in {".pdf", ".dxf"}:
        raise HTTPException(422, "Choose a PDF or DXF for each source.")
    if len(name.encode()) > 255 or any(ord(c) < 32 for c in name):
        raise HTTPException(422, "Source filename is invalid.")
    directory.mkdir()
    path = directory / name
    copy_upload(source, path, max_size)
    return path


def copy_upload(
    source: UploadFile,
    path: Path,
    max_size: int,
    size_error: str = "Each uploaded file must be 25 MiB or smaller.",
) -> int:
    size = 0
    with path.open("xb") as target:
        while chunk := source.file.read(1024 * 1024):
            size += len(chunk)
            if size > max_size:
                raise HTTPException(413, size_error)
            target.write(chunk)
    return size
