"""Which device holds an address at a connection. Two devices at the same connection and the
same address (unit id on a bus, meter number at a data logger) would read one device twice."""

from collections.abc import Iterable, Mapping
from typing import Any

from confluxius.core.endpoints import BLUETOOTH_ADDRESS


def address_key(address: object) -> str:
    """An address as one device: the number 225, the text "225" and " 225 " are the same.
    Empty: no address."""
    if address is None or isinstance(address, bool):
        return ""
    text = str(address).strip()
    try:
        return str(int(text))
    except ValueError:
        return text.upper() if BLUETOOTH_ADDRESS.fullmatch(text) else text


def holder(
    entries: Iterable[Mapping[str, Any]], resource: object, address: object, skip: str = ""
) -> Mapping[str, Any] | None:
    """The entry (other than `skip`) that uses `address` at `resource`; None: it is free."""
    wanted = address_key(address)
    if not wanted or not resource:
        return None
    for entry in entries:
        connection = entry.get("connection")
        if not isinstance(connection, Mapping) or entry.get("id") == skip:
            continue
        if (
            connection.get("resource") == resource
            and address_key(connection.get("address")) == wanted
        ):
            return entry
    return None


def taken(entries: Iterable[Mapping[str, Any]], resource: str) -> list[dict[str, str]]:
    """The addresses in use at `resource`, with the id and the title of their device."""
    found: dict[str, dict[str, str]] = {}
    for entry in entries:
        connection = entry.get("connection")
        if not isinstance(connection, Mapping) or connection.get("resource") != resource:
            continue
        key = address_key(connection.get("address"))
        if key and key not in found:
            found[key] = {"address": key, "id": str(entry.get("id")), "title": label(entry)}
    return list(found.values())


def label(entry: Mapping[str, Any]) -> str:
    """How a person knows the device: its title, else its id."""
    title = entry.get("title")
    return title.strip() if isinstance(title, str) and title.strip() else str(entry.get("id"))
