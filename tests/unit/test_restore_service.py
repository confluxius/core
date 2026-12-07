import asyncio
import errno
import shutil
import threading
import time

import pytest
import test_backup
from test_restore import NOW
from test_restore_pending import PASSWORD, package

from confluxius import restore_service
from confluxius.core.clock import FakeClock
from confluxius.restore_service import RestoreRefused, RestoreService
from confluxius.storage.backup import BackupError
from confluxius.storage.restore_pending import PENDING_DIR, read_pending

dirs = test_backup.dirs
__all__ = ["package"]  # the fixture of the tests of the stage


def new_service(tmp_path, **kwargs):
    data = tmp_path / "new" / "data"
    data.mkdir(parents=True, exist_ok=True)
    return data, RestoreService(data_dir=data, clock=FakeClock(NOW), version="0.1.0", **kwargs)


async def pieces(raw, size=4096):
    for start in range(0, len(raw), size):
        yield raw[start : start + size]


async def send(service, raw, announced=True):
    service.reserve_upload(len(raw) if announced else None)
    await service.upload(pieces(raw))


async def checked(service, password=PASSWORD):
    service.start_check(password)
    states = {service.status()["state"]}
    while service.status()["state"] == "checking":
        await asyncio.sleep(0.01)
    return states


def leftovers(data):
    folder = data / PENDING_DIR
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_upload_check_confirm(tmp_path, package):
    data, service = new_service(tmp_path)

    async def scenario():
        assert service.status() == {"state": "idle", "problem": None, "info": None}
        await send(service, package.read_bytes())
        assert service.status()["state"] == "uploaded"
        assert await checked(service) == {"checking"}
        status = service.status()
        assert (status["state"], status["problem"]) == ("checked", None)
        assert status["info"]["operators"] == ["admin"]
        assert not service.is_confirmed()
        await service.confirm()
        assert service.status()["state"] == "confirmed" and service.is_confirmed()

    asyncio.run(scenario())
    assert read_pending(data)[1] is True


def test_a_wrong_password_can_be_tried_again_without_a_new_upload(tmp_path, package):
    _, service = new_service(tmp_path)

    async def scenario():
        await send(service, package.read_bytes())
        await checked(service, "ganz falsches Passwort")
        status = service.status()
        assert (status["state"], status["problem"]) == ("uploaded", "password_wrong")
        await checked(service)
        assert (service.status()["state"], service.status()["problem"]) == ("checked", None)

    asyncio.run(scenario())


def test_another_failure_drops_the_upload(tmp_path, package):
    data, service = new_service(tmp_path)

    async def scenario():
        await send(service, package.read_bytes()[:-7])
        await checked(service)
        status = service.status()
        assert (status["state"], status["problem"]) == ("idle", "damaged")

    asyncio.run(scenario())
    assert leftovers(data) == []


def test_only_one_upload_or_check_at_a_time(tmp_path, package):
    _, service = new_service(tmp_path)

    async def scenario():
        service.reserve_upload(None)
        with pytest.raises(RestoreRefused, match="restore_busy"):
            service.reserve_upload(None)
        with pytest.raises(RestoreRefused, match="restore_busy"):
            service.start_check(PASSWORD)
        await service.upload(pieces(package.read_bytes()))
        service.start_check(PASSWORD)
        with pytest.raises(RestoreRefused, match="restore_busy"):
            service.start_check(PASSWORD)
        with pytest.raises(RestoreRefused, match="restore_busy"):
            service.reserve_upload(None)
        await service.discard()

    asyncio.run(scenario())


def test_nothing_to_check_or_confirm_is_refused(tmp_path):
    _, service = new_service(tmp_path)

    async def scenario():
        with pytest.raises(RestoreRefused, match="restore_nothing"):
            service.start_check(PASSWORD)
        with pytest.raises(RestoreRefused, match="restore_nothing"):
            await service.confirm()

    asyncio.run(scenario())


@pytest.mark.parametrize("announced", [True, False])
def test_an_upload_beyond_the_limit_is_cut_off(tmp_path, announced):
    data, service = new_service(tmp_path, max_upload=1000)

    async def scenario():
        with pytest.raises(RestoreRefused, match="too_large"):
            await send(service, bytes(5000), announced=announced)
        assert service.status()["state"] == "idle"

    asyncio.run(scenario())
    assert leftovers(data) == []


def test_a_full_disk_while_uploading_leaves_nothing(tmp_path, monkeypatch):
    data, service = new_service(tmp_path)

    def full(handle, chunk):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(restore_service, "_write", full)

    async def scenario():
        with pytest.raises(RestoreRefused, match="no_space"):
            await send(service, bytes(3 * 1024 * 1024))
        assert service.status()["state"] == "idle"

    asyncio.run(scenario())
    assert leftovers(data) == []


@pytest.mark.parametrize("how", ["error", "short"])
def test_a_broken_connection_leaves_nothing(tmp_path, how):
    data, service = new_service(tmp_path)

    async def broken():
        yield b"x" * 100
        if how == "error":
            raise ConnectionResetError

    async def scenario():
        service.reserve_upload(1000)
        with pytest.raises(RestoreRefused, match="upload_interrupted"):
            await service.upload(broken())
        assert service.status()["state"] == "idle"

    asyncio.run(scenario())
    assert leftovers(data) == []


def test_a_cancelled_upload_frees_the_place(tmp_path):
    _, service = new_service(tmp_path)

    async def endless():
        yield b"x"
        await asyncio.sleep(60)

    async def scenario():
        service.reserve_upload(None)
        task = asyncio.create_task(service.upload(endless()))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert service.status()["state"] == "idle"
        service.reserve_upload(None)

    asyncio.run(scenario())


def test_a_stop_during_the_check_ends_in_time(tmp_path, package, monkeypatch):
    data, service = new_service(tmp_path)

    def hanging(*args, cancelled, **kwargs):
        assert cancelled.wait(30)
        raise BackupError("cancelled")

    monkeypatch.setattr(restore_service, "check_upload", hanging)

    async def scenario():
        await send(service, package.read_bytes())
        service.start_check(PASSWORD)
        await asyncio.sleep(0.05)
        begun = time.monotonic()
        await service.close(2.0)
        assert time.monotonic() - begun < 2.0

    asyncio.run(scenario())
    assert read_pending(data) is None


def test_discard_stops_a_check_and_removes_everything(tmp_path, package):
    data, service = new_service(tmp_path)

    async def scenario():
        await send(service, package.read_bytes())
        service.start_check(PASSWORD)
        await service.discard()
        assert service.status() == {"state": "idle", "problem": None, "info": None}

    asyncio.run(scenario())
    assert leftovers(data) == []


def test_a_confirmed_stage_is_seen_after_a_new_start(tmp_path, package):
    _, service = new_service(tmp_path)

    async def scenario():
        await send(service, package.read_bytes())
        await checked(service)
        await service.confirm()

    asyncio.run(scenario())
    _, again = new_service(tmp_path)
    assert again.status()["state"] == "confirmed" and again.is_confirmed()
    with pytest.raises(RestoreRefused, match="restore_busy"):
        again.reserve_upload(None)


def free_space(monkeypatch, tmp_path, free):
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        restore_service.shutil, "disk_usage", lambda path: usage._replace(free=free())
    )


def test_an_upload_may_not_take_the_last_room(tmp_path, monkeypatch):
    _data, service = new_service(tmp_path)
    free_space(monkeypatch, tmp_path, lambda: 200 * 1024**2)

    with pytest.raises(RestoreRefused) as refused:
        service.reserve_upload(10)

    assert refused.value.code == "no_space"


def test_an_upload_without_a_length_stops_before_the_disk_is_full(tmp_path, monkeypatch):
    data, service = new_service(tmp_path)
    free = [10 * 1024**3]
    free_space(monkeypatch, tmp_path, lambda: free[0])

    async def filling():
        for _ in range(8):
            yield bytes(1 << 20)
            free[0] = 100 * 1024**2

    async def scenario():
        service.reserve_upload(None)
        with pytest.raises(RestoreRefused) as refused:
            await service.upload(filling())
        assert refused.value.code == "no_space"

    asyncio.run(scenario())
    assert leftovers(data) == []


def test_an_upload_that_falls_silent_is_given_up(tmp_path):
    _data, service = new_service(tmp_path, idle_timeout=0.05)

    async def silent():
        yield b"x" * 100
        await asyncio.Event().wait()  # a connection that is half open: nothing ever comes

    async def scenario():
        service.reserve_upload(1000)
        async with asyncio.timeout(5):
            with pytest.raises(RestoreRefused) as refused:
                await service.upload(silent())
        assert refused.value.code == "upload_interrupted"
        service.reserve_upload(10)  # the place is free again

    asyncio.run(scenario())


def test_giving_up_during_the_last_write_leaves_nothing(tmp_path, monkeypatch):
    data, service = new_service(tmp_path)

    async def scenario():
        loop = asyncio.get_running_loop()
        plain = restore_service._write

        def writes(handle, chunk):
            asyncio.run_coroutine_threadsafe(service.discard(), loop).result(10)
            plain(handle, chunk)

        monkeypatch.setattr(restore_service, "_write", writes)
        with pytest.raises(RestoreRefused, match="upload_interrupted"):
            await send(service, b"x" * 100)
        assert service.status()["state"] == "idle"

    asyncio.run(scenario())
    assert leftovers(data) == []


def test_confirming_and_giving_up_do_not_hold_up_the_loop(tmp_path, package, monkeypatch):
    _, service = new_service(tmp_path)
    in_the_loop = {}

    def watch(name):
        real = getattr(restore_service, name)

        def call(*args):
            in_the_loop[name] = threading.current_thread() is threading.main_thread()
            return real(*args)

        return call

    async def scenario():
        await send(service, package.read_bytes())
        await checked(service)
        for name in ("confirm_pending", "discard_pending"):
            monkeypatch.setattr(restore_service, name, watch(name))
        await service.confirm()
        await service.discard()

    asyncio.run(scenario())
    assert in_the_loop == {"confirm_pending": False, "discard_pending": False}


def test_nothing_new_begins_while_the_stage_is_being_removed(tmp_path, monkeypatch):
    _, service = new_service(tmp_path)
    removing, go_on = threading.Event(), threading.Event()

    def slow(data_dir):
        removing.set()
        go_on.wait(10)

    async def scenario():
        monkeypatch.setattr(restore_service, "discard_pending", slow)
        task = asyncio.create_task(service.discard())
        await asyncio.to_thread(removing.wait, 10)
        with pytest.raises(RestoreRefused, match="restore_busy"):
            service.reserve_upload(None)
        go_on.set()
        await task

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("number", "code"), [(errno.ENOSPC, "no_space"), (errno.EIO, "restore_failed")]
)
def test_a_disk_that_refuses_the_confirmation_is_named(
    tmp_path, package, monkeypatch, number, code
):
    _, service = new_service(tmp_path)

    def refuse(data_dir):
        raise OSError(number, "no")

    async def scenario():
        await send(service, package.read_bytes())
        await checked(service)
        monkeypatch.setattr(restore_service, "confirm_pending", refuse)
        with pytest.raises(RestoreRefused, match=code):
            await service.confirm()

    asyncio.run(scenario())


def test_what_an_apply_has_begun_cannot_be_withdrawn(tmp_path, package):
    data, service = new_service(tmp_path)

    async def scenario():
        await send(service, package.read_bytes())
        await checked(service)
        await service.confirm()
        (data / PENDING_DIR / "journal.json").write_text("{}", encoding="utf-8")
        with pytest.raises(RestoreRefused, match="restore_unfinished"):
            await service.discard()
        assert service.is_confirmed()
        await service.setup_done()  # a user made by hand changes nothing about that

    asyncio.run(scenario())
    assert "journal.json" in leftovers(data)


def test_an_applied_backup_without_users_is_reported(tmp_path):
    data, service = new_service(tmp_path)
    assert service.setup_summary() == {"confirmed": False, "failed": None, "applied": False}
    (data / "restore-outcome.json").write_text('{"ok": true, "problem": ""}', encoding="utf-8")
    assert service.setup_summary() == {"confirmed": False, "failed": None, "applied": True}
