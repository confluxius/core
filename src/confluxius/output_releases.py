"""The outputs of the devices in the configuration: the master switch, and withdrawing the release
of an output that has vanished from its device.

Every change runs under the lock of the service that changes devices."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import Any, Protocol

from confluxius.core.outputs import ControlState, OutputId, OutputSetting
from confluxius.version_changes import ChangeResult, VersionChanges

log = logging.getLogger(__name__)

_OFF_ATTEMPTS = 3  # of saving the master switch as off, while others write in between
_WITHDRAW_ATTEMPTS = 3  # the same for a release that is withdrawn


def _log_late_end(task: asyncio.Task[bool]) -> None:
    """For a task nobody waits for any more: its error is taken, only the type logged."""
    error = None if task.cancelled() else task.exception()
    if error is not None:
        log.warning("a withdrawal left behind failed: %s", type(error).__name__)


class PresentOutputs(Protocol):
    def present_outputs(self, integration_id: str, device_key: str) -> frozenset[str] | None:
        """The outputs the last discovery of a device showed; None if there was none."""
        ...


class OutputReleases:
    def __init__(
        self,
        control: ControlState | None,
        changes: VersionChanges,
        hooks: PresentOutputs,
        lock: asyncio.Lock,
    ) -> None:
        self._control = control
        self._changes = changes
        self._hooks = hooks
        self._lock = lock
        # the running withdrawals, each with (instance id, device key)
        self._withdrawals: dict[asyncio.Task[bool], tuple[str, str]] = {}
        self._closed = False

    @property
    def stamp(self) -> int:
        """Of the latest withdrawal, for `end_withdrawals`."""
        return 0 if self._control is None else self._control.withdrawal_stamp

    async def set_control_active(self, base_revision: int | None, active: bool) -> ChangeResult:
        """The master switch: saved as a version of its own and applied at once, nothing
        restarts. A switch the YAML file holds cannot be changed, in neither direction.

        Switching off takes effect with the call, before anything is awaited, and stays in
        effect even if it cannot be saved. It only tightens, so `base_revision` does not
        hold it back. Only a later change that was saved lifts it: an off its own, an on
        unless another off arrived since it was asked for."""
        control = self._control
        if control is None:  # nobody knows whose the switch is: nothing is saved
            return ChangeResult(False, "control_not_available")
        if control.yaml_owns_switch:
            return ChangeResult(False, "section_owned_by_yaml")
        if not active:
            control.block_off()
        ticket = control.off_ticket  # no await since the call: nothing came in between
        async with self._lock:
            if active:
                result = await self._save_switch(base_revision, True)
            else:
                result = await self._save_off()
            if result.ok:
                control.lift_block(ticket)
        return result

    async def _save_off(self) -> ChangeResult:
        """Save the off on whatever is active now. Some changes are written without the
        lock (master data), so one may get in between."""
        result = await self._save_switch(self._changes.active_revision, False)
        for _ in range(_OFF_ATTEMPTS - 1):
            if result.code != "stale_revision":
                break
            result = await self._save_switch(self._changes.active_revision, False)
        return result if result.ok else replace(result, control_off_unsaved=True)

    async def _save_switch(self, base_revision: int | None, active: bool) -> ChangeResult:
        before = self._changes.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        previous = await self._changes.content(before)
        content = {**previous, "control": {**previous.get("control", {}), "active": active}}
        return await self._changes.apply(content, before)  # the state takes it over on commit

    async def control_info(self) -> dict[str, object]:
        """The master switch as it applies right now, where it comes from, whether it can
        be changed here, and the base revision of a change. `unsaved_off`: it is off, and
        the stored configuration does not say so (or cannot be read)."""
        control = self._control
        revision, content = await self._stored_switch(control)
        owned = control is not None and control.yaml_owns_switch
        section = {} if content is None else content.get("control", {})
        # what cannot be read is taken to be in a version, if there is one
        saved = revision is not None if content is None else "active" in section
        if owned:
            source = "yaml"
        else:
            source = "version" if saved else "default"
        return {
            "active": control is not None and control.active,
            "source": source,
            "editable": control is not None and not owned,
            "revision": revision,
            "unsaved_off": control is not None
            and control.blocked_off
            and section.get("active") is not False,
        }

    async def _stored_switch(
        self, control: ControlState | None
    ) -> tuple[int | None, Mapping[str, Any] | None]:
        """The active revision and its content (None if it cannot be read while control is
        blocked off: that it is off must be shown even now)."""
        while True:  # the state and the revision it is told with belong together
            revision = self._changes.active_revision
            try:
                content = await self._changes.content(revision)
            except Exception as error:
                if control is None or not control.blocked_off:
                    raise
                log.warning("cannot read the stored switch: %s", type(error).__name__)
                content = None
            if revision == self._changes.active_revision:
                return revision, content

    async def withdraw_outputs(self, instance_id: str, device_key: str) -> bool:
        """Save as withdrawn what is stored as allowed and has vanished from the device, in
        a version that applies at once. True if nothing is left to save. If it cannot be
        saved the outputs stay locked, until the next start."""
        gone: set[OutputId] = set()
        reason: str | None = None
        async with self._lock:
            try:
                for _ in range(_WITHDRAW_ATTEMPTS):
                    refused = await self._save_withdrawal(instance_id, device_key, gone)
                    if refused is None:
                        return True
                    reason = refused.code
                    if reason != "stale_revision":
                        break
            except Exception as error:  # noqa: BLE001 - nobody waits who could be told
                reason = type(error).__name__
            if self._control is not None:
                for released in gone:  # a version may have unlocked them meanwhile
                    self._control.lock_again(released)
                self._control.withdraw_absent(self._hooks.present_outputs)
        log.warning(
            "output_withdraw_not_saved: instance %s device %s (%s)",
            instance_id,
            device_key,
            reason,
        )
        return False

    async def _save_withdrawal(
        self, instance_id: str, device_key: str, gone: set[OutputId]
    ) -> ChangeResult | None:
        """One attempt, on content and revision read anew: others write without the lock.
        None if nothing is left to save, else the refusal. `gone` gets what is to be
        withdrawn."""
        before = self._changes.active_revision
        content = await self._changes.content(before)
        present = self._hooks.present_outputs(instance_id, device_key)  # as it is now
        entries = content.get("integrations", [])
        entry = next((e for e in entries if e.get("id") == instance_id), None)
        if entry is None:
            return None
        devices = entry.get("devices") or {}
        device = devices.get(device_key) or {}
        outputs = dict(device.get("outputs") or {})
        found = self._withdraw_in(outputs, (instance_id, device_key), present, gone)
        if not found:
            return None
        changed = {**entry, "devices": {**devices, device_key: {**device, "outputs": outputs}}}
        content["integrations"] = [changed if e is entry else e for e in entries]
        saved = await self._changes.apply(content, before)
        if not saved.ok:
            return saved
        for output in found:
            log.warning(
                "output_withdrawn: instance %s device %s output %s",
                instance_id,
                device_key,
                output,
            )
        return None

    def _withdraw_in(
        self,
        outputs: dict[str, Any],
        owner: tuple[str, str],
        present: Collection[str] | None,
        gone: set[OutputId],
    ) -> list[str]:
        """Lock the allowed outputs that are gone (or were seen to be gone) in `outputs`; the
        names found, and `gone` gets their ids."""
        found = []
        for output, raw in outputs.items():  # only values change, never the keys
            if not OutputSetting.from_entry(raw).allowed:
                continue
            output_id = (*owner, output)
            setting = None if self._control is None else self._control.setting(output_id)
            # also one that was seen to be gone and is back before this could be saved: a
            # restart must not allow it again
            locked = setting is not None and setting.withdrawn
            if locked or (present is not None and output not in present):
                outputs[output] = {**raw, "allowed": False, "withdrawn": True}
                found.append(output)
                gone.add(output_id)
        return found

    def start_withdrawal(self, instance_id: str, device_key: str) -> None:
        """Run `withdraw_outputs` in the background, once the lock is free."""
        if self._closed:
            log.warning(
                "output_withdraw_not_saved: instance %s device %s (closed)",
                instance_id,
                device_key,
            )
            return
        task = asyncio.create_task(
            self.withdraw_outputs(instance_id, device_key), name=f"withdraw:{instance_id}"
        )
        self._withdrawals[task] = (instance_id, device_key)
        task.add_done_callback(lambda ended: self._withdrawals.pop(ended, None))

    async def close(self, timeout: float) -> None:
        """Take no further withdrawal; wait for those under way, then cancel them. Returns
        within `timeout` seconds: a commit is seen through even when cancelled, and one
        that hangs is left behind."""
        self._closed = True
        running = dict(self._withdrawals)
        if not running:
            return
        _, pending = await asyncio.wait(running, timeout=timeout / 2)
        if not pending:
            return
        for task in pending:
            task.cancel()
            log.warning(
                "output_withdraw_not_saved: instance %s device %s (stopped)", *running[task]
            )
        _, stuck = await asyncio.wait(pending, timeout=timeout / 2)
        for task in stuck:
            task.add_done_callback(_log_late_end)

    def check(self) -> None:
        """After a version that may have unlocked something: lock again what is known to
        be gone, and save that, as well as what is locked and allowed by the version, also
        if it is back. To be called with no await since the version applied."""
        if self._control is None:
            return
        gone = self._control.withdraw_absent(self._hooks.present_outputs)
        for device in gone | self._control.unsaved_withdrawals():
            self.start_withdrawal(*device)

    def end_withdrawals(self, integration_id: str, saved: Mapping[str, Any], stamp: int) -> None:
        """What the user has just saved counts now, not a withdrawal from before the
        request. One from after it stays, and is saved once the lock is free."""
        if self._control is None:
            return
        for device_key, outputs in saved.items():
            kept = False
            for output in outputs:
                output_id = (integration_id, device_key, output)
                self._control.forget_withdrawn(output_id, stamp)
                setting = self._control.setting(output_id)
                kept = kept or (setting is not None and setting.withdrawn)
            if kept:
                self.start_withdrawal(integration_id, device_key)
