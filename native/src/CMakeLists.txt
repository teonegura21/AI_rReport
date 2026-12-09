# The native modules. Each subdirectory declares one module with rr_add_module()
# (cmake/RrModule.cmake): it may include only the public headers of the modules
# it links, so the layering below is enforced by the build, not by convention.
# Dependencies come first.
add_subdirectory(core)        # errors as values, assertions, strings, time spans, short ids, hashing
add_subdirectory(text)        # text made comparable: tokens, sentences, numbers by value, names, quote alignment, BM25
add_subdirectory(json)        # JSON values, JSON Schema checks, and where each value of a JSON text stands
add_subdirectory(transcript)  # captions into numbered, timed sentences; punctuation by projection
add_subdirectory(grounding)   # cited prose checked against its evidence: markers, quotes (W3C selectors), numbers, names
add_subdirectory(reason)      # many answers, one decision: votes, waves, order-swapped judgements, selection
