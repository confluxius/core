"""Who the device of one run of an instance is: read at the start, and asked again while the
instance runs. A firmware that lacks points of the profile leaves them out.

One object serves one run. It reads with a job of its own, which the scheduler never sees, and
registers and plans through what the host hands it. Never logs what the device told."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import replace

from confluxius.core.clock import CANCEL_GRACE, Clock, abandon, wait_tasks, within
from confluxius.core.readplan import PlannedGroup, plan_groups
from confluxius.core.registry import Registry, RegistryError
from confluxius.core.scheduler import LastRun, ReadJob, run_once
from confluxius.plugin_api import (
    DeviceProfile,
    Discovery,
    PluginError,
    Priority,
    ProfileVariant,
    ReadGroup,
    firmware_numbers,
)
from confluxius.plugins.identity import (
    UNKNOWN,
    Identity,
    IdentityReport,
    firmware_excluded,
    identification_points,
    identity_from_run,
    merge,
    report_for,
    restrict_discovery,
)

log = logging.getLogger(__name__)

IDENTIFY_GROUP = "identify"
IDENTIFY_FIRST_RETRY = 30.0  # seconds until the first new try if the start could not read it
IDENTIFY_RETRY = 600.0  # between tries while the identification is unread
IDENTIFY_REREAD = 86_400.0  # between reads once it is known
IDENTIFY_SKIP_RETRY = 60.0  # between looks while a due read is held back by the night
IDENTIFY_READ_BUDGET = 5.0  # at most this long (and a third of the setup budget)


def _no_publish(*_: object) -> bool:
    return False


def _offline_expected(job: ReadJob) -> bool:
    """Is the device expected to be silent now? The rule is not ours: a failing one counts as no."""
    check = job.offline_expected
    if check is None:
        return False
    try:
        return bool(check())
    except Exception:  # noqa: BLE001
        return False


def identity_job(
    instance: str,
    profile: DeviceProfile,
    variant: ProfileVariant,
    make_job: Callable[[PlannedGroup], ReadJob],
) -> ReadJob | None:
    """The job that reads the identification points, or None if the variant addresses none."""
    points = tuple(
        p
        for p in identification_points(profile)
        if p in variant.points and p not in variant.unsupported
    )
    if not points:
        return None
    try:
        (group,) = plan_groups(
            profile,
            variant,
            [ReadGroup(name=IDENTIFY_GROUP, points=points)],
            default_interval=IDENTIFY_REREAD,
            instance=instance,
        )
        job = make_job(group)
    except Exception as error:  # noqa: BLE001 - identification is never a reason to fail
        log.warning(
            "plugin instance %s: identification not planned: %s", instance, type(error).__name__
        )
        return None
    # nothing is published: the points are helpers
    return replace(job, group=replace(group, publish=frozenset()), publish=_no_publish)


class DeviceIdentity:
    def __init__(
        self,
        instance: str,
        discovery: Discovery,
        profile: DeviceProfile,
        profiles: Sequence[DeviceProfile],
        job: ReadJob | None,
        *,
        clock: Clock,
        registry: Registry,
        device_uid: str,
        read_budget: float,
    ) -> None:
        self._instance = instance
        self._discovery = discovery  # before the firmware filter
        self._profile = profile
        self._profiles = profiles  # those a suggestion may name
        self._job = job  # None: there is nothing to read with
        self._clock = clock
        self._registry = registry
        self._device_uid = device_uid
        self._read_budget = min(IDENTIFY_READ_BUDGET, read_budget)
        self._firmware_confirmed = False  # the text came from the device, not the registry
        self._task: asyncio.Task[None] | None = None
        self.report: IdentityReport | None = None  # what was learned; None before the first read

    async def read_first(self) -> Discovery:
        """Read the identification; returns the discovery without what the firmware lacks."""
        identity = UNKNOWN if self._job is None else await self._read_guarded(self._job)
        self._firmware_confirmed = identity.firmware is not None
        if identity.firmware is None:  # unread or only in part: the stored firmware still holds
            identity = merge(self._stored(), identity)
        restricted = self._restricted(identity)
        self._learn(identity)
        return restricted

    def watch(
        self,
        register: Callable[[Discovery], object],
        renew: Callable[[Discovery], bool] | None,
    ) -> None:
        """Ask again from now on, until `cancel`: soon and often while the identity is unknown,
        daily when known. A new firmware first renews the read plan (`renew`; None: there is no
        plan), then the device is registered anew."""
        if self._job is not None and self.report is not None:
            self._task = asyncio.create_task(
                self._reread(self._job, register, renew), name=f"identity:{self._instance}"
            )

    async def cancel(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            for hung in await wait_tasks(self._clock, [task], CANCEL_GRACE):
                abandon(hung, "identification task")

    def _restricted(self, identity: Identity) -> Discovery:
        excluded = firmware_excluded(self._profile, identity.numbers)
        discovery = self._discovery
        if identity.model is None:
            discovery = replace(discovery, model=self._model_told_before() or discovery.model)
        return restrict_discovery(discovery, excluded, identity)

    def _model_told_before(self) -> str:
        """The model the device told in an earlier run, or "". It is not part of the identity,
        which is of this run. The name of a profile was not told by the device, and a model this
        profile does not read could never be corrected."""
        identify = self._profile.identify
        if self._job is None or identify is None:
            return ""
        if identify.model_point not in self._job.group.points:
            return ""
        try:
            model = self._registry.device(self._device_uid).model
        except RegistryError:
            return ""
        return "" if model in {p.model for p in self._profiles} else model

    def _learn(self, identity: Identity) -> None:
        self.report = report_for(self._profile, self._profiles, identity)

    async def _read_run(self, job: ReadJob) -> LastRun:
        """One run of the identification job, within its time budget. Raises TimeoutError."""
        run = run_once(job, priority=Priority.SCHEDULED, clock=self._clock)
        return await within(self._clock, run, self._read_budget)

    async def _read_guarded(self, job: ReadJob) -> Identity:
        """The first read of the identification; UNKNOWN if it fails or takes too long. Failed
        reads count in the availability of the device like any read job."""
        try:
            run = await self._read_run(job)
        except TimeoutError:
            log.warning("plugin instance %s: identification timed out", self._instance)
            return UNKNOWN
        except Exception as error:  # noqa: BLE001 - never a reason to fail the start
            self._warn_failed(error)
            return UNKNOWN
        if run.error is not None:
            log.warning(
                "plugin instance %s: identification not read: %s", self._instance, run.error
            )
        return identity_from_run(self._profile, run)

    def _warn_failed(self, error: Exception) -> None:
        log.warning(
            "plugin instance %s: identification failed: %s", self._instance, type(error).__name__
        )

    def _stored(self) -> Identity:
        """What the registry remembers of the firmware of the device, as an unread identity."""
        identify = self._profile.identify
        try:
            text = self._registry.device(self._device_uid).firmware
        except RegistryError:
            return UNKNOWN
        if not text or identify is None:
            return UNKNOWN
        return Identity(None, text, None, firmware_numbers(text, identify.firmware_pattern), False)

    def _delay(self, identity: Identity, *, first: bool, skipped: bool, failed: bool) -> float:
        """How long to wait before the next look at the identification."""
        if skipped:
            return IDENTIFY_SKIP_RETRY  # look again soon: the night may be over
        if not identity.read:
            return IDENTIFY_FIRST_RETRY if first else IDENTIFY_RETRY
        if failed or (not self._firmware_confirmed and self._reads_firmware()):
            return IDENTIFY_RETRY  # a new plan failed, or the firmware is not confirmed yet
        return IDENTIFY_REREAD

    def _reads_firmware(self) -> bool:
        identify = self._profile.identify
        return (
            self._job is not None
            and identify is not None
            and identify.firmware_point in self._job.group.points
        )

    async def _reread(
        self,
        job: ReadJob,
        register: Callable[[Discovery], object],
        renew: Callable[[Discovery], bool] | None,
    ) -> None:
        """Ends silently when the context is closed."""
        first = True
        skipped = False  # the last turn was skipped because the device is expected to be silent
        failed = False  # the last attempt did not succeed (no answer, or no new read plan)
        while self.report is not None:
            identity = self.report.identity
            delay = self._delay(identity, first=first, skipped=skipped, failed=failed)
            first = False
            await self._clock.sleep(delay)
            skipped = _offline_expected(job)
            if skipped:
                continue
            outcome = await self._try_reread(job, identity, register, renew)
            if outcome is None:
                return
            failed = outcome

    async def _try_reread(
        self,
        job: ReadJob,
        old: Identity,
        register: Callable[[Discovery], object],
        renew: Callable[[Discovery], bool] | None,
    ) -> bool | None:
        """One guarded re-read: True if it did not succeed, None when the context is closed."""
        try:
            return await self._reread_once(job, old, register, renew)
        except PluginError as error:
            if error.code == "closed":
                return None
            log.warning("plugin instance %s: identification: %s", self._instance, error.code)
        except Exception as error:  # noqa: BLE001 - the re-reading must not end by itself
            self._warn_failed(error)
        return True

    async def _reread_once(
        self,
        job: ReadJob,
        old: Identity,
        register: Callable[[Discovery], object],
        renew: Callable[[Discovery], bool] | None,
    ) -> bool:
        """One re-read. True if it did not succeed: no answer, or a new read plan that could
        not be made."""
        try:
            run = await self._read_run(job)
        except TimeoutError:
            return True
        found = identity_from_run(self._profile, run)
        if not found.read:
            return True
        identity = merge(old, found)
        confirmed = self._firmware_confirmed or found.firmware is not None
        if identity == old:
            self._firmware_confirmed = confirmed
            return False
        restricted = self._restricted(identity)
        new_plan = renew if identity.numbers != old.numbers else None
        # plan first: if that fails nothing changes and the next try may succeed
        if new_plan is not None and not new_plan(restricted):
            log.error("instance %s: read plan not renewed after a firmware change", self._instance)
            return True
        self._firmware_confirmed = confirmed
        self._learn(identity)
        register(restricted)
        if new_plan is not None:
            log.info("instance %s: firmware changed, read plan renewed", self._instance)
        return False
