import asyncio

import pytest
from test_session import Health, setup

from confluxius.core.clock import FakeClock
from confluxius.plugin_api import CommunicationError, Priority


def test_control_transaction_respects_health_when_asked():
    async def scenario():
        session, _peer = setup(FakeClock(), health=Health(blocked=7.0))
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.CONTROL, respect_health=True):
                pass
        assert raised.value.code == "device_blocked" and raised.value.params == {"retry_in": 7.0}

    asyncio.run(scenario())


def test_control_transaction_ignores_health_by_default():
    async def scenario():
        session, _peer = setup(FakeClock(), health=Health(blocked=7.0))
        async with session.transaction("1", Priority.CONTROL):
            pass

    asyncio.run(scenario())


def test_respect_health_lets_a_healthy_device_through():
    async def scenario():
        session, _peer = setup(FakeClock(), health=Health(blocked=0.0))
        async with session.transaction("1", Priority.CONTROL, respect_health=True):
            pass

    asyncio.run(scenario())


def test_a_transaction_without_health_records_nothing():
    # a setup test over a running device's connection must not count toward any device's health
    async def scenario():
        health = Health()
        session, _peer = setup(FakeClock(), health=health)
        async with session.transaction("1", Priority.MANUAL, record_health=False):
            pass
        with pytest.raises(CommunicationError):
            async with session.transaction("2", Priority.MANUAL, record_health=False):
                raise CommunicationError("response_timeout")
        assert health.records == []
        async with session.transaction("1", Priority.MANUAL):
            pass
        assert health.records == [("1", True)]

    asyncio.run(scenario())
