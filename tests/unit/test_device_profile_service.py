"""The profile file follows its device: a new device gets a fresh one, a removed device keeps
its file aside."""

from test_integration_service import FakeHooks, integration, resource, scenario, service_of


class ProfileHooks(FakeHooks):
    def forget_profile(self, integration_id):
        self.calls.append(("forget_profile", integration_id))


def steps(hooks):
    return [call[0] for call in hooks.calls]


def test_adding_puts_an_older_file_aside_before_the_start(tmp_path):
    async def body(versions):
        hooks = ProfileHooks()
        assert (await service_of(versions, hooks).add(None, integration(), resource())).ok
        assert steps(hooks) == ["forget_profile", "start"]
        assert hooks.calls[0] == ("forget_profile", "netz")

    scenario(tmp_path, body)


def test_a_failed_add_leaves_no_file_in_place(tmp_path):
    async def body(versions):
        hooks = ProfileHooks(fail="device_profile_unwritable")
        result = await service_of(versions, hooks).add(None, integration(), resource())
        assert (result.ok, result.code) == (False, "device_profile_unwritable")
        assert steps(hooks) == ["forget_profile", "start", "stop", "forget_profile"]

    scenario(tmp_path, body)


def test_removing_puts_the_file_aside_after_the_stop(tmp_path):
    async def body(versions):
        hooks = ProfileHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        del hooks.calls[:]
        assert (await service.remove(1, "netz")).ok
        assert steps(hooks) == ["stop", "forget_profile"]

    scenario(tmp_path, body)


def test_a_removal_that_is_rolled_back_keeps_the_file(tmp_path):
    async def body(versions):
        hooks = ProfileHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        del hooks.calls[:]
        hooks.stop_fail = True
        assert not (await service.remove(1, "netz")).ok
        assert "forget_profile" not in steps(hooks)

    scenario(tmp_path, body)


def test_a_change_of_a_device_keeps_its_file(tmp_path):
    async def body(versions):
        hooks = ProfileHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        del hooks.calls[:]
        assert (await service.update(1, "netz", {"title": "Keller"})).ok
        assert "forget_profile" not in steps(hooks)

    scenario(tmp_path, body)
