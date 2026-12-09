# Test tree of the native modules.
#   testkit/    helpers shared by every suite (Result assertions, temporary directories)
#   unit/<m>/   one GoogleTest executable per module
#   fuzz/       fuzz targets: their corpora replayed by CTest under every build;
#               libFuzzer binaries with RR_FUZZ (cmake/RrFuzzing.cmake)
#   mutants/    mutation specs, run by scripts/mutate.py (not a CTest target)
add_subdirectory(testkit)
add_subdirectory(unit)
add_subdirectory(fuzz)
