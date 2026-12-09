# rr_reason — how many answers become one decision (docs/design/reasoning.md of
# rReport, kept in docs/archive): votes per item and waves of samples where they
# disagree (vote), a judge's preference counted only if it survives swapping the
# order (pairwise), and the best candidate by criteria in order of importance
# (select). Pure functions: no I/O, no model, no threads.
rr_add_module(reason
    SOURCES
        pairwise.cpp
        select.cpp
        vote.cpp
    PUBLIC_DEPS
        rr::core)
