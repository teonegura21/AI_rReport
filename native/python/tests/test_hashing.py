"""BLAKE3 from Python (alfred_native.hashing): the published vectors, and the buffer boundary."""

from __future__ import annotations

import array
import itertools
import mmap
import os
import threading
import typing

import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    from collections.abc import Buffer

# BLAKE3's own test vectors (test_vectors/test_vectors.json in BLAKE3 1.8.7, the
# version native/ builds): the hash of `pattern(n)`, at lengths on either side of
# the 1024-byte chunk and of the tree's levels, so that every path is taken.
VECTORS = {
    0: "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262",
    1: "2d3adedff11b61f14c886e35afa036736dcd87a74d27b5c1510225d0f592e213",
    1023: "10108970eeda3eb932baac1428c7a2163b0e924c9a9e25b35bba72b28f70bd11",
    1024: "42214739f095a406f3fc83deb889744ac00df831c10daa55189b5d121c855af7",
    1025: "d00278ae47eb27b34faecf67b4fe263f82d5412916c1ffd97c8cb7fb814b8444",
    2048: "e776b6028c7cd22a4d0ba182a8bf62205d2ef576467e838ed6f2529b85fba24a",
    2049: "5f4d72f40d7a5f82b15ca2b2e44b1de3c2ef86c426c95c1af0b6879522563030",
    3072: "b98cb0ff3623be03326b373de6b9095218513e64f1ee2edd2525c7ad1e5cffd2",
    3073: "7124b49501012f81cc7f11ca069ec9226cecb8a2c850cfe644e327d22d3e1cd3",
    8193: "bab6c09cb8ce8cf459261398d2e7aef35700bf488116ceb94a36d0f5f1b7bc3b",
    31744: "62b6960e1a44bcc1eb1a611a8d6235b6b4b78f32e7abc4fb4c6cdcce94895c47",
    102400: "bc3e3d41a1146b069abffad3c0d44860cf664390afce4d9661f7902e7943e085",
}
ABC = "6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85"


def pattern(length: int) -> bytes:
    """Return the vectors' input: the bytes 0, 1, ..., 250, then 0 again, and so on."""
    return bytes(i % 251 for i in range(length))


def hexdigest(*pieces: Buffer) -> str:
    hasher = Blake3()
    for piece in pieces:
        hasher.update(piece)
    return hasher.hexdigest()


@pytest.mark.parametrize(("length", "expected"), VECTORS.items())
def test_the_published_vectors_hold(length: int, expected: str) -> None:
    assert hexdigest(pattern(length)) == expected


def test_a_digest_is_its_hex_as_32_bytes() -> None:
    hasher = Blake3()
    hasher.update(b"abc")
    assert hasher.digest() == bytes.fromhex(ABC)
    assert len(hasher.digest()) == 32


@given(data=st.binary(max_size=5000), cuts=st.lists(st.integers(0, 5000), max_size=8))
def test_hashing_in_pieces_is_hashing_the_whole(data: bytes, cuts: list[int]) -> None:
    bounds = [0, *sorted(min(cut, len(data)) for cut in cuts), len(data)]
    pieces = [data[begin:end] for begin, end in itertools.pairwise(bounds)]
    assert hexdigest(*pieces) == hexdigest(data)


def test_a_digest_does_not_end_the_hash() -> None:
    hasher = Blake3()
    hasher.update(b"ab")
    first = hasher.hexdigest()
    hasher.update(b"c")
    assert first == hexdigest(b"ab")
    assert hasher.hexdigest() == ABC


def test_any_contiguous_buffer_is_read_in_place() -> None:
    data = pattern(3073)
    with mmap.mmap(-1, len(data)) as mapped:
        mapped.write(data)
        buffers: list[Buffer] = [data, bytearray(data), memoryview(data), memoryview(data)[1:], mapped]
        digests = [hexdigest(buffer) for buffer in buffers]
    assert digests == [VECTORS[3073]] * 3 + [hexdigest(data[1:]), VECTORS[3073]]


def test_a_buffer_of_wider_items_is_hashed_as_its_bytes() -> None:
    words = array.array("I", [1, 2, 3])
    assert hexdigest(words) == hexdigest(words.tobytes())


def test_a_str_is_refused_it_must_be_encoded_first() -> None:
    with pytest.raises(TypeError):
        Blake3().update("abc")  # pyright: ignore[reportArgumentType]


def test_a_buffer_that_is_not_contiguous_is_refused() -> None:
    with pytest.raises(BufferError):
        Blake3().update(memoryview(b"abcdef")[::2])


def test_threads_hash_in_parallel_and_may_share_a_hasher() -> None:
    chunk = os.urandom(1 << 16)
    shared = Blake3()
    results: list[str] = []

    def work() -> None:
        own = Blake3()
        for _ in range(64):
            own.update(chunk)
            shared.update(chunk)
        results.append(own.hexdigest())

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    expected = hexdigest(chunk * 64)
    assert results == [expected] * 8
    assert shared.hexdigest() == hexdigest(chunk * 64 * 8), "identical chunks: any order gives one hash"
