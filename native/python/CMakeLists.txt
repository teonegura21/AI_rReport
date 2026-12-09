# alfred_native._native: the Python extension (nanobind) and its type stubs,
# installed into the alfred_native package of the alfred-native wheel, which
# scikit-build-core builds from native/pyproject.toml.
find_package(Python 3.13 REQUIRED COMPONENTS Interpreter Development.Module)
execute_process(
    COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
    OUTPUT_VARIABLE nanobind_ROOT
    OUTPUT_STRIP_TRAILING_WHITESPACE
    COMMAND_ERROR_IS_FATAL ANY)
find_package(nanobind CONFIG REQUIRED)

# NB_STATIC: nanobind's own library is linked into this one module.
# NB_SUPPRESS_WARNINGS: nanobind's and Python's headers are system headers, so
#   the project's warnings (rr_target_warnings) hold this file, not them.
# PROTECT_STACK: nanobind drops the stack protector to save space; this module
#   reads what models write, so it keeps the hardening.
nanobind_add_module(_native NB_STATIC NB_SUPPRESS_WARNINGS PROTECT_STACK alfred_native.cpp)
target_link_libraries(_native PRIVATE rr::grounding rr::text rr::core)
target_compile_features(_native PRIVATE cxx_std_23)
rr_target_warnings(_native)

# Stubs read from the built module, so that pyright checks Alfred's calls
# into it strictly; py.typed says the package has them. INCLUDE_PRIVATE: the
# boundary's tests call _raise_error, which must be typed too.
nanobind_add_stub(_native_stub
    MODULE _native
    OUTPUT _native.pyi
    PYTHON_PATH $<TARGET_FILE_DIR:_native>
    MARKER_FILE py.typed
    INCLUDE_PRIVATE
    DEPENDS _native)

# Component "python", the only one the wheel installs (pyproject.toml): the
# fetched dependencies' own install rules (headers, pkg-config files) stay out.
install(TARGETS _native LIBRARY DESTINATION alfred_native COMPONENT python)
install(FILES "${CMAKE_CURRENT_BINARY_DIR}/_native.pyi" "${CMAKE_CURRENT_BINARY_DIR}/py.typed"
        DESTINATION alfred_native COMPONENT python)
