# One GoogleTest executable per module; see rr_add_test_suite() in cmake/RrModule.cmake.
add_subdirectory(core)
add_subdirectory(text)
add_subdirectory(json)
add_subdirectory(transcript)
add_subdirectory(grounding)
add_subdirectory(reason)
