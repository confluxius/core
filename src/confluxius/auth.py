"""Users, roles and tokens (phase 8c-1).

Every request is checked against an in-memory copy of the live tokens (`authenticate`), so
the check costs a dictionary lookup, never a database access, and a revoked token fails at
once. Password derivation (scrypt) runs in a thread, one at a time; a second login waits
`BUSY_WAIT_SECONDS` and then answers `busy`. Wrong passwords are slowed down in front of the
routes, per client address (`web/limits.py`), not here.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import os
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from confluxius.core.clock import Clock
from confluxius.core.credentials import (
    SETUP_ALPHABET,
    AuthError,
    Principal,
    Role,
    dummy_verify,
    hash_password,
    new_setup_code,
    new_token,
    normalize_setup_code,
    token_hash,
    verify_password,
)
from confluxius.storage import auth as store
from confluxius.storage.commands import iso
from confluxius.storage.database import Database

log = logging.getLogger(__name__)

SETUP_CODE_FILE = "setup-code.txt"
BUSY_WAIT_SECONDS = 2.0
TOUCH_INTERVAL_SECONDS = 60.0


async def _nothing() -> None:
    # what `setup_done` does until the restore of the first setup hangs itself in
    pass


@dataclass(slots=True)
class _Live:
    token_id: int
    user_id: int | None
    user: str | None
    role: Role
    expires_at: datetime | None
    last_touch: float | None = None


def _parse(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


class AuthService:
    def __init__(
        self,
        database: Database | None,
        clock: Clock,
        *,
        session_hours: float,
        data_dir: Path,
        log_code: bool = False,
        web_port: int = 8470,
    ) -> None:
        # in the container the log is where the owner looks (Container Manager): the code itself
        # goes there, not only the path of its file
        self._log_code = log_code
        self._web_port = web_port
        self._db = database
        self._clock = clock
        self._session = timedelta(hours=session_hours)
        self._code_path = data_dir / SETUP_CODE_FILE
        self._live: dict[str, _Live] = {}
        self._by_id: dict[int, str] = {}
        self._users = 0
        self._code: str | None = None
        self._derive_lock = asyncio.Lock()
        self._setup_lock = asyncio.Lock()
        self.touches = 0
        # the backups open with the password of the first operator: whoever keeps their key
        # is told wherever that password is at hand (in a worker thread; True: new key)
        self.password_seen: Callable[[int, str, str], bool] | None = None
        self.key_renewed: Callable[[], None] = lambda: None
        # a restore of the first setup: while one is confirmed no user is made (the restart
        # would overwrite it); a user made otherwise ends what was uploaded
        self.setup_blocked: Callable[[], bool] = lambda: False
        self.setup_done: Callable[[], Awaitable[None]] = _nothing

    @property
    def available(self) -> bool:
        return self._db is not None

    @property
    def enforcing(self) -> bool:
        return self._db is not None and self._users > 0

    @property
    def setup_pending(self) -> bool:
        return self._code is not None

    async def start(self) -> None:
        if self._db is None:
            return
        self._users = await self._db.call(store.user_count)
        rows = await self._db.call(store.load_live_tokens)
        users = {u.id: u.name for u in await self._db.call(store.list_users)}
        for row in rows:
            self._remember(row, users.get(row.user_id) if row.user_id else None)
        if self._users == 0:
            self._code = self._read_code_file() or new_setup_code()
            self._write_code_file()
            if self._log_code:
                log.warning(
                    "no user yet: open https://<address of this device>:%d/ and enter the"
                    " one-time setup code %s",
                    self._web_port,
                    self._code,
                )
        else:
            self._remove_code_file()

    # ---- the setup code file --------------------------------------------------------

    def _write_code_file(self) -> None:
        try:
            self._code_path.write_text((self._code or "") + "\n", encoding="utf-8")
            with contextlib.suppress(OSError):
                os.chmod(self._code_path, 0o600)
            log.warning("no user yet: the one-time setup code is in %s", self._code_path)
        except OSError as error:
            log.warning(
                "cannot write the setup code file %s: %s", self._code_path, type(error).__name__
            )

    def _read_code_file(self) -> str | None:
        """The code in the file if it has the shape of a setup code (`auth reset` writes one)."""
        try:
            text = self._code_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        plain = normalize_setup_code(text)
        if len(plain) == 12 and set(plain) <= set(SETUP_ALPHABET):
            return text
        return None

    def _remove_code_file(self) -> None:
        with contextlib.suppress(OSError):
            self._code_path.unlink(missing_ok=True)

    # ---- the in-memory token map ------------------------------------------------------

    def _remember(self, row: store.TokenRow, user: str | None) -> None:
        expires = None if row.expires_at is None else _parse(row.expires_at)
        self._live[row.hash] = _Live(row.id, row.user_id, user, Role(row.role), expires)
        self._by_id[row.id] = row.hash

    def _forget(self, token_id: int) -> None:
        digest = self._by_id.pop(token_id, None)
        if digest is not None:
            self._live.pop(digest, None)

    def _forget_user(self, user_id: int, keep: int | None = None) -> None:
        for live in list(self._live.values()):
            if live.user_id == user_id and live.token_id != keep:
                self._forget(live.token_id)

    def authenticate(self, token: str) -> Principal | None:
        if self._db is None:
            return None
        live = self._live.get(token_hash(token))
        if live is None:
            return None
        now = self._clock.utc_now()
        if live.expires_at is not None and now >= live.expires_at:
            return None
        mono = self._clock.monotonic()
        if live.last_touch is None or mono - live.last_touch >= TOUCH_INTERVAL_SECONDS:
            live.last_touch = mono
            self._touch(live.token_id, now)
        return Principal(live.token_id, live.user, live.role)

    def is_live(self, token_id: int) -> bool:
        """Whether a token is still valid (not revoked, not expired); for open streams."""
        digest = self._by_id.get(token_id)
        live = None if digest is None else self._live.get(digest)
        if live is None or self._db is None:
            return False
        return live.expires_at is None or self._clock.utc_now() < live.expires_at

    def _touch(self, token_id: int, now: datetime) -> None:
        database = self._db
        if database is None:
            return
        self.touches += 1
        stamp = iso(now)
        try:
            database.submit(lambda conn: store.touch_token(conn, token_id, stamp))
        except RuntimeError:  # the database is shutting down
            pass

    # ---- derivation, one at a time ----------------------------------------------------

    async def _derive(self, work, *args):
        try:
            await asyncio.wait_for(self._derive_lock.acquire(), BUSY_WAIT_SECONDS)
        except TimeoutError:
            raise AuthError("busy") from None
        try:
            return await asyncio.to_thread(work, *args)
        finally:
            self._derive_lock.release()

    async def _hash(self, password: str) -> str:
        try:
            return await self._derive(hash_password, password)
        except ValueError:
            raise AuthError("password_too_short") from None

    def _require(self) -> Database:
        if self._db is None:
            raise AuthError("auth_unavailable")
        return self._db

    async def _offer_password(self, user_id: int, password: str, password_hash: str) -> None:
        """Pass the password of the first operator on. Never fails what the user asked for."""
        hook, database = self.password_seen, self._db
        if hook is None or database is None:
            return
        try:
            first = await database.call(store.first_operator)
            if first is None or first.id != user_id or first.password != password_hash:
                return
            if await self._derive(hook, user_id, password, password_hash):
                self.key_renewed()
        except Exception as error:  # noqa: BLE001 - signing in must work without backups
            log.warning("backup key not updated: %s", type(error).__name__)

    async def user_name(self, user_id: int) -> str | None:
        """The name of a user, or None if there is no such user (any more)."""
        if self._db is None:
            return None
        users = await self._db.call(store.list_users)
        return next((user.name for user in users if user.id == user_id), None)

    # ---- login, logout, setup ------------------------------------------------------

    async def login(self, name: str, password: str) -> tuple[str, Principal, datetime]:
        database = self._require()
        user = await database.call(lambda conn: store.get_user(conn, name))
        if user is None or user.disabled:
            await self._derive(dummy_verify, password)
            raise AuthError("login_invalid")
        if not await self._derive(verify_password, password, user.password):
            raise AuthError("login_invalid")
        issued = await self._issue(user, "session", self._session)
        await self._offer_password(user.id, password, user.password)
        return issued

    async def _issue(
        self, user: store.UserRow, label: str, lifetime: timedelta
    ) -> tuple[str, Principal, datetime]:
        """The user row is read again in the transaction that stores the token: a user who was
        demoted, locked, deleted or given a new password while the password was being checked
        gets no token (`login_invalid`), or one with the role it has now."""
        database = self._require()
        token, digest = new_token()
        now = self._clock.utc_now()
        expires = now + lifetime

        def work(conn):
            role = store.insert_session_token(
                conn, user.id, user.password, digest, label, iso(now), iso(expires)
            )
            if role is None:
                return None
            return role, store.session_token_id(conn, digest)

        issued = await database.call(work)
        if issued is None:
            raise AuthError("login_invalid")
        role, token_id = issued
        row = store.TokenRow(
            token_id, user.id, role, digest, label, iso(now), iso(expires), None, None
        )
        self._remember(row, user.name)
        return token, Principal(token_id, user.name, Role(role)), expires

    async def logout(self, principal: Principal) -> None:
        database = self._require()
        stamp = iso(self._clock.utc_now())
        self._forget(principal.token_id)
        await database.call(lambda conn: store.revoke_token(conn, principal.token_id, stamp))

    def _check_setup_code(self, code: str) -> None:
        if self._users > 0:
            raise AuthError("already_set_up")
        offered = normalize_setup_code(code).encode()
        valid = False
        if self._code is not None:  # the code of this run or the one in the file now
            for expected in (self._code, self._read_code_file()):
                if expected is not None:
                    same = hmac.compare_digest(offered, normalize_setup_code(expected).encode())
                    valid = valid or same
        if not valid:
            raise AuthError("setup_code_invalid")

    async def require_setup_code(self, code: str) -> None:
        """For what is allowed only with the one-time code while no user exists: raises
        AuthError (`already_set_up`, `setup_code_invalid`)."""
        self._require()
        async with self._setup_lock:
            self._check_setup_code(code)

    async def setup(self, code: str, name: str, password: str) -> Principal:
        database = self._require()
        async with self._setup_lock:
            self._check_setup_code(code)
            if self.setup_blocked():
                raise AuthError("restore_pending")
            hashed = await self._hash(password)
            now = iso(self._clock.utc_now())
            try:
                user_id = await database.call(
                    lambda conn: store.insert_user(conn, name, Role.OPERATOR, hashed, now)
                )
            except sqlite3.IntegrityError:
                raise AuthError("user_exists") from None
            self._users += 1
            self._code = None
            self._remove_code_file()
            await self._offer_password(user_id, password, hashed)
            try:
                await self.setup_done()
            except Exception as error:  # noqa: BLE001 - the user is made; the setup stands
                log.warning("after the setup: %s", type(error).__name__)
            return Principal(0, name, Role.OPERATOR)

    # ---- management (the routes check the caller's role) -----------------------------

    async def create_user(self, name: str, password: str, role: Role) -> None:
        database = self._require()
        hashed = await self._hash(password)
        now = iso(self._clock.utc_now())
        try:
            user_id = await database.call(
                lambda conn: store.insert_user(conn, name, role.value, hashed, now)
            )
        except sqlite3.IntegrityError:
            raise AuthError("user_exists") from None
        self._users = await database.call(store.user_count)
        await self._offer_password(user_id, password, hashed)

    async def list_users(self) -> list[store.UserRow]:
        return await self._require().call(store.list_users)

    async def _user(self, name: str) -> store.UserRow:
        user = await self._require().call(lambda conn: store.get_user(conn, name))
        if user is None:
            raise AuthError("unknown_user")
        return user

    async def update_user(
        self,
        name: str,
        *,
        role: Role | None = None,
        password: str | None = None,
        disabled: bool | None = None,
    ) -> None:
        database = self._require()
        user = await self._user(name)
        hashed = None if password is None else await self._hash(password)
        stamp = iso(self._clock.utc_now())
        code = await database.call(
            lambda conn: store.update_user(
                conn,
                user.id,
                role=None if role is None else role.value,
                password=hashed,
                disabled=disabled,
                now=stamp,
            )
        )
        if code is not None:
            raise AuthError(code)
        if (
            (disabled and not user.disabled)
            or (role is not None and role.value != user.role)
            or hashed is not None
        ):
            self._forget_user(user.id)
        if password is not None and hashed is not None:
            await self._offer_password(user.id, password, hashed)

    async def change_own_password(self, principal: Principal, current: str, new: str) -> None:
        """The caller changes the password of its own account. This session stays signed in,
        every other token of the account ends."""
        database = self._require()
        if principal.user is None:
            raise AuthError("role_forbidden")
        user = await self._user(principal.user)
        if new == current:
            raise AuthError("password_unchanged")
        hashed = await self._hash(new)
        if not await self._derive(verify_password, current, user.password):
            raise AuthError("password_wrong")
        stamp = iso(self._clock.utc_now())
        code = await database.call(
            lambda conn: store.change_password(
                conn, user.id, user.password, hashed, principal.token_id, stamp
            )
        )
        if code is not None:
            raise AuthError(code)
        self._forget_user(user.id, keep=principal.token_id)
        await self._offer_password(user.id, new, hashed)

    async def delete_user(self, name: str) -> None:
        database = self._require()
        user = await self._user(name)
        code = await database.call(lambda conn: store.delete_user(conn, user.id))
        if code is not None:
            raise AuthError(code)
        self._forget_user(user.id)
        self._users = await database.call(store.user_count)

    async def create_token(
        self,
        role: Role,
        label: str,
        expires_in_days: float | None = None,
        user: str | None = None,
    ) -> tuple[str, store.TokenRow]:
        database = self._require()
        owner = None if user is None else await self._user(user)
        token, digest = new_token()
        now = self._clock.utc_now()
        expires = None if expires_in_days is None else iso(now + timedelta(days=expires_in_days))
        user_id = None if owner is None else owner.id
        token_id = await database.call(
            lambda conn: store.insert_token(
                conn, user_id, role.value, digest, label, iso(now), expires
            )
        )
        row = store.TokenRow(
            token_id, user_id, role.value, digest, label, iso(now), expires, None, None
        )
        self._remember(row, None if owner is None else owner.name)
        return token, row

    async def list_tokens(self) -> list[store.TokenRow]:
        return await self._require().call(store.list_tokens)

    async def revoke_token(self, token_id: int) -> None:
        database = self._require()
        stamp = iso(self._clock.utc_now())
        done = await database.call(lambda conn: store.revoke_token(conn, token_id, stamp))
        if not done:
            raise AuthError("unknown_token")
        self._forget(token_id)

    def status(self) -> dict[str, object]:
        return {
            "available": self.available,
            "users": self._users,
            "tokens": len(self._live),
            "setup_pending": self.setup_pending,
            "enforcing": self.enforcing,
        }


async def _open_for_cli(data_dir: Path) -> Database:
    data_dir.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240  # command line, no event loop to keep free
    database = Database(
        data_dir / store.AUTH_DB,
        migrations=store.AUTH_MIGRATIONS,
        thread_name="confluxius-auth-cli",
        recover=False,
        synchronous="FULL",
    )
    await database.open(datetime.now(UTC))
    return database


async def cli_add_operator(
    data_dir: Path,
    name: str,
    password: str,
    password_seen: Callable[[int, str, str], bool] | None = None,
) -> bool:
    """Add an operator without the API (`confluxius auth setup`). Having access to the data
    directory is the same authority as editing the file, so this also recovers a lost login.
    Returns True when it was the first user (the setup code file is then removed). A running
    platform picks the new user up at its next start."""
    try:
        hashed = hash_password(password)
    except ValueError:
        raise AuthError("password_too_short") from None
    database = await _open_for_cli(data_dir)
    try:
        now = iso(datetime.now(UTC))
        first = await database.call(store.user_count) == 0
        try:
            user_id = await database.call(
                lambda conn: store.insert_user(conn, name, Role.OPERATOR.value, hashed, now)
            )
        except sqlite3.IntegrityError:
            raise AuthError("user_exists") from None
        leader = await database.call(store.first_operator)
        if password_seen is not None and leader is not None and leader.id == user_id:
            try:
                password_seen(user_id, password, hashed)
            except Exception as error:  # noqa: BLE001 - the user is added all the same
                log.warning("backup key not updated: %s", type(error).__name__)
    finally:
        await database.close()
    if first:
        with contextlib.suppress(OSError):
            (data_dir / SETUP_CODE_FILE).unlink(missing_ok=True)
    return first


async def cli_reset(data_dir: Path) -> Path | None:
    """Write a fresh one-time setup code (`confluxius auth reset`). Only while no user exists;
    returns None when users exist (add an operator with `auth setup` instead)."""
    database = await _open_for_cli(data_dir)
    try:
        if await database.call(store.user_count) > 0:
            return None
    finally:
        await database.close()
    path = data_dir / SETUP_CODE_FILE
    path.write_text(new_setup_code() + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return path
