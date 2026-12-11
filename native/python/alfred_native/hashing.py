"""Content hashing, from rr/core: BLAKE3, the hash that addresses the vault.

``Blake3`` is fed as ``hashlib``'s hashers are: ``update`` with bytes as they
come, then ``hexdigest``. It takes any contiguous buffer (bytes, bytearray,
memoryview, mmap), read in place. A digest does not end the hash: more may be
added after it.

Every call releases the GIL while the C++ works, so threads hashing different
files run in parallel. Threads may share one hasher, which takes a lock for
each call; the order of their updates is theirs to settle. The rules are the
C++'s, stated in native/src/core/include/rr/core/hash.hpp.
"""

from __future__ import annotations

from alfred_native._native import Blake3

__all__ = ["Blake3"]
