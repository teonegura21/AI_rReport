-- m0001, undone: the database as it was before, but for its extensions. They
-- are the database's, not this schema's: vector is a superuser's to create and
-- drop, and keeping all three lets the schema be made again at once.

DROP TABLE
    ops_log,
    entity_embedding, proposition_embedding, segment_embedding,
    decision, user_fact_evidence, user_fact,
    relation_evidence, relation,
    attribute_evidence, attribute, predicate,
    verdict_evidence, verdict,
    assertion, proposition, mention, entity_alias, entity,
    embedding_model, segment, artifact, capture, source_identifier, source,
    node;

DROP FUNCTION
    entity_embedding_inherit(), proposition_embedding_inherit(), segment_embedding_inherit(),
    relation_inherit(), attribute_inherit(), verdict_inherit(), assertion_inherit(), mention_inherit(),
    entity_alias_inherit(), segment_inherit(), artifact_inherit(), capture_inherit(), source_identifier_inherit(),
    append_only(), evidence_rises(), evidence_raises(), facet_label_is_its_nodes(), facet_takes_its_node(),
    facet_makes_its_node(),
    label_never_falls();

DROP TYPE
    operation, fact_status, fact_kind, relation_status, relation_type, value_type, verdict_value, modality, stance,
    proposition_kind, assigner, entity_type, artifact_kind, capture_via, source_status, source_kind, node_kind, label;
