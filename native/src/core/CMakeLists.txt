# rr_core — what every native module stands on: errors as values (Result,
# ADR-0007 of rReport, kept), assertions, string helpers, time spans,
# letter-prefixed short ids (S12, P7) and content hashing (BLAKE3, SHA-256).
# Pure functions and plain values: no I/O beyond hashing a file, no threads.
rr_add_module(core
    SOURCES
        assert.cpp
        error.cpp
        hash.cpp
        strings.cpp
        time_span.cpp
    PRIVATE_DEPS
        BLAKE3::blake3
        OpenSSL::Crypto)
