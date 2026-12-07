"""The container of an encrypted backup (`.cfxbackup`): a clear header, then blocks of
ChaCha20-Poly1305 over a zlib stream.

Layout: MAGIC, 4 bytes header length (big endian), header (UTF-8 JSON), blocks. Every block
holds BLOCK bytes of the packed stream, only the last one fewer (it may be empty). Its nonce
is an 11 byte block counter and one byte that says "last"; MAGIC, length and header are the
associated data of every block. Cutting, reordering and changing therefore fail to decrypt.
"""

from __future__ import annotations

import json
import secrets
import zlib
from collections.abc import Mapping
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"CFXBACKUP1\n"
BLOCK = 1 << 20
_TAG = 16
MAX_HEADER = 64 * 1024
_SALT_BYTES = 32


class ContainerError(Exception):
    """`str(error)` is a keyword: `not_a_backup`, `damaged`, `too_large`."""


def _file_cipher(key: bytes, salt: bytes) -> ChaCha20Poly1305:
    derived = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"confluxius-backup-file-v1"
    ).derive(key)
    return ChaCha20Poly1305(derived)


def _nonce(counter: int, last: bool) -> bytes:
    return counter.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


class ContainerWriter:
    """A write-only file: what is written is packed, encrypted and passed on. `finish` must be
    called; without it the result does not read."""

    def __init__(self, out: BinaryIO, key: bytes, header: Mapping[str, object]) -> None:
        salt = secrets.token_bytes(_SALT_BYTES)
        raw = json.dumps({**header, "salt": salt.hex()}, sort_keys=True).encode("utf-8")
        if len(raw) > MAX_HEADER:
            raise ContainerError("too_large")
        self._aad = MAGIC + len(raw).to_bytes(4, "big") + raw
        out.write(self._aad)
        self._out = out
        self._cipher = _file_cipher(key, salt)
        self._packer = zlib.compressobj(1)
        self._pending = bytearray()
        self._counter = 0

    def write(self, data: bytes) -> int:
        self._pending += self._packer.compress(data)
        # strictly more than a block: the last block is only written by `finish`
        while len(self._pending) > BLOCK:
            self._emit(bytes(self._pending[:BLOCK]), last=False)
            del self._pending[:BLOCK]
        return len(data)

    def finish(self) -> None:
        self._pending += self._packer.flush()
        while len(self._pending) >= BLOCK:
            self._emit(bytes(self._pending[:BLOCK]), last=False)
            del self._pending[:BLOCK]
        self._emit(bytes(self._pending), last=True)
        self._pending.clear()

    def _emit(self, block: bytes, *, last: bool) -> None:
        self._out.write(self._cipher.encrypt(_nonce(self._counter, last), block, self._aad))
        self._counter += 1


def _read_full(source: BinaryIO, size: int) -> bytes:
    """`size` bytes, fewer only at the end of the source: a stream may hand out less per call,
    and a short block must not be taken for the last one."""
    data = bytearray()
    while len(data) < size:
        piece = source.read(size - len(data))
        if not piece:
            break
        data += piece
    return bytes(data)


def read_header(source: BinaryIO) -> tuple[dict, bytes]:
    """(header, associated data); the source then stands at the first block."""
    start = _read_full(source, len(MAGIC) + 4)
    if len(start) != len(MAGIC) + 4 or not start.startswith(MAGIC):
        raise ContainerError("not_a_backup")
    length = int.from_bytes(start[len(MAGIC) :], "big")
    if length > MAX_HEADER:
        raise ContainerError("not_a_backup")
    raw = _read_full(source, length)
    if len(raw) != length:
        raise ContainerError("damaged")
    try:
        header = json.loads(raw.decode("utf-8"))
        bytes.fromhex(header["salt"])
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ContainerError("damaged") from None
    return header, start + raw


class ContainerReader:
    """A read-only file over the unpacked content. The end is only reported after the last
    block was authenticated and the packed stream was complete."""

    def __init__(self, source: BinaryIO, key: bytes, *, limit: int) -> None:
        header, self._aad = read_header(source)
        self.header = header
        self._source = source
        self._cipher = _file_cipher(key, bytes.fromhex(header["salt"]))
        self._unpacker = zlib.decompressobj()
        self._plain = bytearray()
        self._counter = 0
        self._left = limit
        self._ahead = _read_full(source, BLOCK + _TAG)
        self._done = False
        self._full = False  # the unpacker may still hold output

    def read(self, size: int = -1) -> bytes:
        while size < 0 or len(self._plain) < size:
            if not self._more():
                break
        take = len(self._plain) if size < 0 else size
        result = bytes(self._plain[:take])
        del self._plain[:take]
        return result

    def drain(self) -> None:
        """Read to the end: only then is the whole file known to be intact."""
        while self.read(BLOCK):
            pass  # nothing to keep: reading is what checks the file

    def _more(self) -> bool:
        """Unpack the next piece, never more than BLOCK at once; False at the proven end."""
        if self._full or self._unpacker.unconsumed_tail:
            self._unpack(self._unpacker.unconsumed_tail)
            return True
        if self._done:
            if not self._unpacker.eof or self._unpacker.unused_data:
                raise ContainerError("damaged")
            return False
        block, self._ahead = self._ahead, _read_full(self._source, BLOCK + _TAG)
        self._done = not self._ahead
        try:
            packed = self._cipher.decrypt(_nonce(self._counter, self._done), block, self._aad)
        except InvalidTag:
            raise ContainerError("damaged") from None
        self._counter += 1
        self._unpack(packed)
        return True

    def _unpack(self, packed: bytes) -> None:
        try:
            plain = self._unpacker.decompress(packed, BLOCK)
        except zlib.error:
            raise ContainerError("damaged") from None
        self._full = len(plain) == BLOCK and not self._unpacker.eof
        self._left -= len(plain)
        if self._left < 0:
            raise ContainerError("too_large")
        self._plain += plain
