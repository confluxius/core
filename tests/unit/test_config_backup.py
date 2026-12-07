import pytest

from confluxius.storage.config_backup import BACKUP_DIR, Backup, newest_backup, write_backup

T = "2026-11-21T12:00:00Z"


def backup(revision):
    return Backup(revision, T, f'{{"rev": {revision}}}')


def test_backup_is_written_and_read_back(tmp_path):
    write_backup(tmp_path, backup(3))
    assert (tmp_path / BACKUP_DIR / "rev-000003.json").exists()
    assert newest_backup(tmp_path) == backup(3)


def test_keeps_twenty(tmp_path):
    for revision in range(1, 26):
        write_backup(tmp_path, backup(revision))
    names = sorted(p.name for p in (tmp_path / BACKUP_DIR).iterdir())
    assert names == [f"rev-{r:06d}.json" for r in range(6, 26)]


def test_unreadable_newest_falls_back(tmp_path, caplog):
    write_backup(tmp_path, backup(4))
    (tmp_path / BACKUP_DIR / "rev-000005.json").write_bytes(b"\x00garbage{")
    assert newest_backup(tmp_path).revision == 4
    assert "rev-000005.json" in caplog.text


def test_wrong_revision_inside_is_skipped(tmp_path):
    write_backup(tmp_path, backup(4))
    (tmp_path / BACKUP_DIR / "rev-000005.json").write_text(
        '{"revision": 9, "activated_at": "x", "content": "{}"}', encoding="utf-8"
    )
    assert newest_backup(tmp_path).revision == 4


def test_no_backup_dir(tmp_path):
    assert newest_backup(tmp_path) is None


def test_no_temporary_file_left(tmp_path):
    write_backup(tmp_path, backup(1))
    write_backup(tmp_path, backup(2))
    assert sorted(p.name for p in (tmp_path / BACKUP_DIR).iterdir()) == [
        "rev-000001.json",
        "rev-000002.json",
    ]


def test_write_failure_raises(tmp_path):
    (tmp_path / BACKUP_DIR).write_text("not a directory", encoding="utf-8")
    with pytest.raises(OSError):
        write_backup(tmp_path, backup(1))
