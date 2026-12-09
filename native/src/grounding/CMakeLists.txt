# rr_grounding — what code can verify of a model's cited prose: its markers
# ("[S12]", read exactly, and never by a model), and, against the evidence a
# sentence cites, its quotations (verbatim, anchored by W3C selectors), its
# numbers (by value) and its names. The successor of rReport's fidelity
# module, whose rules it keeps (docs/archive).
rr_add_module(grounding
    SOURCES
        checks.cpp
        cited.cpp
    PUBLIC_DEPS
        rr::text
    PRIVATE_DEPS
        rr::core)
