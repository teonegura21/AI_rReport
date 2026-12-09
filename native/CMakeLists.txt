# Alfred's native layer — the C++ components Alfred calls from Python.
#
# These are the parts of rReport (tag rreport-final, c05805c) that are pure,
# I/O-free and verified hardest: Unicode-correct text comparison, caption
# parsing, where each value of a JSON text stands, and the rules that combine
# many model answers into one decision. Alfred's grounding checks stand on them:
# code, not a model, says whether a quote is really in its source.
#
# Every module lives in src/<module>/ and is declared with rr_add_module()
# (cmake/RrModule.cmake), which enforces layering: a module can only include the
# public headers of the modules it links against. The C++ namespace stays `rr`,
# as in rReport, so that history and blame stay readable; Python sees the
# modules as `alfred_native` (python/, added with the bindings).
cmake_minimum_required(VERSION 3.28)

project(alfred_native
    VERSION 0.1.0
    DESCRIPTION "Alfred's native components: text, transcripts, JSON spans, reasoning, grounding"
    LANGUAGES C CXX)

# ---------------------------------------------------------------------------
# Options (presets in CMakePresets.json set these for each workflow).
# ---------------------------------------------------------------------------
option(RR_BUILD_TESTS "Build the unit tests and the fuzz corpora's replays" ON)
option(RR_WARNINGS_AS_ERRORS "Treat compiler warnings as errors" OFF)
option(RR_FORCE_FETCH "Ignore system packages and build pinned dependency versions" OFF)
option(RR_FUZZ "Build libFuzzer targets (Clang, with a sanitizer; cmake/RrFuzzing.cmake)" OFF)
option(RR_BUILD_PYTHON "Build the Python extension alfred_native (python/; pyproject.toml turns it on)" OFF)
set(RR_SANITIZE "" CACHE STRING "Sanitizers to enable: 'address;undefined', 'thread', or empty")
set(RR_CLANG_TIDY "" CACHE STRING
    "clang-tidy command line applied to Alfred's targets only (never to dependencies)")

# ---------------------------------------------------------------------------
# Language settings. C++23 for std::expected; no GNU extensions.
# ---------------------------------------------------------------------------
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_C_STANDARD 11)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
# Position-independent code everywhere: the static libraries are linked into
# the Python extension module, which is a shared object.
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
# We do not use C++20 modules; skipping the dependency scan speeds up builds.
set(CMAKE_CXX_SCAN_FOR_MODULES OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Debug CACHE STRING "Build type" FORCE)
endif()

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")

include(RrToolchainCheck)   # fail early, with an explanation, on unsupported compilers
include(RrSanitizers)       # global: must precede dependencies so they are instrumented too
include(RrFuzzing)          # global too: libFuzzer's coverage instrumentation (RR_FUZZ)
include(RrWarnings)
include(RrModule)
include(RrDependencies)

if(RR_BUILD_TESTS)
    enable_testing()
    include(GoogleTest)
endif()

add_subdirectory(src)

if(RR_BUILD_TESTS)
    add_subdirectory(tests)
endif()

if(RR_BUILD_PYTHON)
    add_subdirectory(python)
endif()

message(STATUS "alfred_native ${PROJECT_VERSION}: tests=${RR_BUILD_TESTS} sanitize='${RR_SANITIZE}' "
               "fuzz=${RR_FUZZ} python=${RR_BUILD_PYTHON} werror=${RR_WARNINGS_AS_ERRORS}")
