"""Kitewake's own files when Windows refuses a write: a full disk, or another program that holds the file."""

import errno
import tempfile

import logs
import pytest
import win32con
import win32file
from library import Library


def test_kitewake_starts_while_another_program_holds_its_log(tmp_path):
    """Word and Excel open a text file so that nobody else can. Before, main() ended there: no panel, no tray."""
    held = win32file.CreateFile(str(tmp_path / logs.NAME), win32con.GENERIC_READ, 0, None, win32con.CREATE_NEW, 0, None)
    try:
        assert logs.start(tmp_path) is None
        logs.log.error("said to nobody")
        assert logs.tail(5) == []
    finally:
        held.Close()
    assert logs.start(tmp_path)


def test_a_save_on_a_full_disk_keeps_the_old_library_and_leaves_no_part_behind(tmp_path, monkeypatch):
    library = Library(tmp_path / "library.dat")
    library.notes["*"] = "Reply in French"
    library.save()
    before = library.path.read_bytes()
    create = tempfile.NamedTemporaryFile

    def full(**options):
        file = create(**options)

        def write(data):
            file.file.write(data[:10])
            raise OSError(errno.ENOSPC, "No space left on device")

        file.write = write
        return file

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", full)
    library.notes["*"] = "Reply in German"
    with pytest.raises(OSError, match="No space"):
        library.save()
    assert library.path.read_bytes() == before
    assert [file.name for file in tmp_path.glob("*") if file.is_file()] == ["library.dat"]
