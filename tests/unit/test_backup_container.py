import io
import os
import tarfile

import pytest

from confluxius.storage.backup_container import (
    BLOCK,
    MAGIC,
    ContainerError,
    ContainerReader,
    ContainerWriter,
)

KEY = bytes(range(32))


def pack(data, header=None):
    out = io.BytesIO()
    writer = ContainerWriter(out, KEY, header or {"format": 1})
    writer.write(data)
    writer.finish()
    return out.getvalue()


def unpack(raw, key=KEY, limit=1 << 30):
    reader = ContainerReader(io.BytesIO(raw), key, limit=limit)
    out = bytearray()
    while piece := reader.read(65536):
        out += piece
    return bytes(out)


@pytest.mark.parametrize("size", [0, 1, BLOCK - 11, BLOCK, BLOCK + 1, 3 * BLOCK + 7])
def test_round_trip_random(size):
    data = os.urandom(size)
    assert unpack(pack(data)) == data


@pytest.mark.parametrize("size", [BLOCK, 2 * BLOCK, 50 * BLOCK + 3])
def test_round_trip_compressible(size):
    data = bytes(size)
    assert unpack(pack(data)) == data


class Dribbling(io.BytesIO):
    """A source that hands out small pieces, as a stream from the network may."""

    def read(self, size=-1):
        return super().read(1000 if size < 0 else min(size, 1000))


def test_a_source_that_hands_out_small_pieces_reads_the_same():
    data = os.urandom(3 * BLOCK)
    reader = ContainerReader(Dribbling(pack(data)), KEY, limit=1 << 30)
    assert reader.read() == data
    reader.drain()


def blocks(raw):
    start = len(MAGIC) + 4 + int.from_bytes(raw[len(MAGIC) : len(MAGIC) + 4], "big")
    body = raw[start:]
    return raw[:start], [body[i : i + BLOCK + 16] for i in range(0, len(body), BLOCK + 16)]


def test_cut_reordered_changed_and_extended_files_fail():
    raw = pack(os.urandom(3 * BLOCK))
    head, parts = blocks(raw)
    variants = [
        head + b"".join(parts[:-1]),
        head + b"".join([parts[1], parts[0], *parts[2:]]),
        raw[:-1],
        raw + b"x",
        raw[:20] + bytes([raw[20] ^ 1]) + raw[21:],
        head,
    ]
    for broken in variants:
        with pytest.raises(ContainerError):
            unpack(broken)


def test_wrong_key_and_foreign_file():
    with pytest.raises(ContainerError, match="damaged"):
        unpack(pack(b"x"), key=bytes(32))
    with pytest.raises(ContainerError, match="not_a_backup"):
        unpack(b"PK\x03\x04 something else entirely")


def test_limit_stops_a_bomb():
    with pytest.raises(ContainerError, match="too_large"):
        unpack(pack(bytes(20 * BLOCK)), limit=5 * BLOCK)


def test_tar_stream_through_the_container():
    out = io.BytesIO()
    writer = ContainerWriter(out, KEY, {"format": 1})
    data = os.urandom(2 * BLOCK + 5)
    with tarfile.open(fileobj=writer, mode="w|") as tar:
        info = tarfile.TarInfo("confluxius.db")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    writer.finish()
    reader = ContainerReader(io.BytesIO(out.getvalue()), KEY, limit=1 << 30)
    with tarfile.open(fileobj=reader, mode="r|") as tar:
        (member,) = [(m.name, tar.extractfile(m).read()) for m in tar]
    reader.drain()
    assert member == ("confluxius.db", data)
