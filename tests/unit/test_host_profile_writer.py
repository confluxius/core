"""The host offers a profile writer for a verified, unchanged profile with an adapter writer."""

import asyncio
from dataclasses import replace

from test_host_scheduling import PROFILE, FakeConnection, FakeScheduler, build
from test_host_use_profile import Learner, discovery
from test_host_write_points import Writing

from confluxius.core.registry import device_uid
from confluxius.plugin_api.profile import Verification
from confluxius.plugins.profile_writer import ProfileWriter

UID = device_uid("dev", "SN1")


class WritingConnection(FakeConnection):
    def __init__(self, writer="writer", reader="reader"):
        super().__init__(reader)
        self._writer = writer

    def writer(self):
        return self._writer


def writer_of(cls, connection, **config):
    scheduler = FakeScheduler()
    host, clock = build(cls, scheduler, connection=connection, **config)

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await asyncio.sleep(0.01)
        found = host.facts.writer(UID)
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return found, scheduler

    return asyncio.run(scenario())


def test_profile_plugin_gets_a_writer():
    connection = WritingConnection()
    found, scheduler = writer_of(Learner, connection)
    assert isinstance(found, ProfileWriter)
    (job, *_) = scheduler.added
    # the same connection and variant as the read job of the device
    assert found._connection is connection is job.connection
    assert found._variant is job.variant


class LearnsUnverified(Learner):
    async def run(self):
        profile = replace(PROFILE, verification=Verification.UNVERIFIED)
        self.context.use_profile(discovery(self.context), profile, "modbus")
        await asyncio.Event().wait()


def test_unverified_profile_has_no_writer():
    found, _ = writer_of(LearnsUnverified, WritingConnection())
    assert found is None


def test_modified_profile_has_no_writer():
    found, _ = writer_of(Learner, WritingConnection(), profile_modified=True)
    assert found is None


def test_plugin_with_own_write_keeps_it():
    found, _ = writer_of(Writing, WritingConnection())
    assert isinstance(found, Writing)


def test_adapter_without_writer_gives_none():
    found, _ = writer_of(Learner, WritingConnection(writer=None))
    assert found is None
    found, _ = writer_of(Learner, FakeConnection())  # a connection that cannot even ask
    assert found is None
