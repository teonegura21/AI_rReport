-- m0002, undone: the database as m0001 left it.
--
-- Two of m0002's triggers sit on m0001's tables, and would outlive the tables
-- they name if they were not dropped first: the next rising label would fail.

DROP TRIGGER node_raises_context_packs ON node;
DROP TRIGGER segment_raises_context_packs ON segment;

DROP TABLE call_memo, model_call, hosted_audit, hosted_switch, context_pack_item, context_pack, declassification;

DROP FUNCTION hosted_audit_admits();

DROP TYPE call_outcome, engine, budget_class;
