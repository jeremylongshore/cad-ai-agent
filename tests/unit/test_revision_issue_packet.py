"""Issue ZIP retries, integrity controls and failed publication."""

import io
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile

import pytest

from cad_dxf_agent.core.issue_packet import issue_packet
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.models.config_schema import RuleConfig
from tests.unit.test_issue_revision import SHEET, approved


def test_concurrent_publication_and_receipt_retries(tmp_path):
    packet = tmp_path / "sheet.zip"
    args = approved()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda _: issue_packet(SHEET, *args, packet), range(2))
    assert first == second
    content = packet.read_bytes()
    stamp = packet.stat().st_mtime_ns
    assert issue_packet(SHEET, *args, packet) == first
    assert packet.stat().st_mtime_ns == stamp
    with ZipFile(io.BytesIO(content)) as archive:
        assert archive.testzip() is None
        assert archive.read("source.dxf") == SHEET.read_bytes()
        assert archive.read("issue/preview.json") == args[0]
    with pytest.raises(ReviewError, match="differs"):
        issue_packet(SHEET, *approved(revision="D"), packet)
    assert packet.read_bytes() == content
    packet.write_bytes(content + b" ")
    with pytest.raises(ReviewError, match="differs"):
        issue_packet(SHEET, *args, packet)
    assert packet.read_bytes() == content + b" "


def test_failed_compression_preserves_existing_file_and_drawing(tmp_path, monkeypatch):
    original = SHEET.read_bytes()
    packet = tmp_path / "sheet.zip"
    packet.write_bytes(b"Earlier delivery")
    native = ZipFile.open

    def fail(self, name, *args, **kwargs):
        if name.filename == "issue/receipt.json":
            raise OSError("disk full")
        return native(self, name, *args, **kwargs)

    monkeypatch.setattr(ZipFile, "open", fail)
    with pytest.raises(ReviewError, match="disk full"):
        issue_packet(SHEET, *approved(), packet)
    assert packet.read_bytes() == b"Earlier delivery"
    assert list(tmp_path.iterdir()) == [packet]
    assert SHEET.read_bytes() == original


def test_desktop_protected_layers_prevent_packet_creation(tmp_path):
    with pytest.raises(ReviewError, match="Protected layer"):
        issue_packet(
            SHEET, *approved(), tmp_path / "issue.zip", rules=RuleConfig(protected_layers=["Sheet"])
        )
    assert not list(tmp_path.iterdir())
