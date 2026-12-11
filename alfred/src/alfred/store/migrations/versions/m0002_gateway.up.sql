-- m0002: the model gateway's tables (A3; docs/plan.md, §4.2 and §11.1).
--
-- * context packs: what a request is built from, row by row (§5.5);
-- * declassifications: the one bridge from personal to public (lock 2);
-- * the hosted switch: one row stops every hosted call (lock 4);
-- * the hosted audit: every request that leaves the box, written before it
--   leaves (lock 4); and the database's own check of what may leave (lock 3);
-- * the call memo: a run's answers, replayed inside an unfinished step;
-- * the model calls: what each call was, took and cost.
--
-- Two kinds of table, by what may happen to their rows:
-- * The record (declassification, hosted_switch, hosted_audit) is
--   append-only, as m0001's verdicts and ops log are: never changed, never
--   deleted. It names rows elsewhere by value, never by foreign key. A record
--   that nothing may change must neither stop a source from being deleted,
--   nor be changed by its deletion.
-- * Working data (context_pack, context_pack_item, call_memo, model_call) is
--   never changed, but goes when its time is up: a pack with what used it, a
--   memo with its run, a call after its retention.

-- ---- vocabularies ----------------------------------------------------------------

-- How much thought a request may take (§6.3), from least to most.
CREATE TYPE budget_class AS ENUM ('reflex', 'normal', 'deep', 'max');
-- Which engine answers: the one on the box, or the hosted one.
CREATE TYPE engine AS ENUM ('local', 'hosted');
-- How a call ended. "refused": the gateway would not send it (a lock, a budget).
CREATE TYPE call_outcome AS ENUM ('answered', 'refused', 'failed', 'timed_out', 'cancelled');

-- ---- declassifications (lock 2) ---------------------------------------------------------

-- A personal request ("check if he's bullshitting", in a voice note) turned by
-- a local model into a task spec written from public material alone ("verify
-- claims P3 and P7 of source S"). The spec is what a hosted request may carry;
-- the request never is. Shown in the audit view, as it was written.
--
-- Its label is the spec's: public, because the spec is what was declassified.
-- To revoke it, raise it: no hosted request may carry a spec that is not
-- public. A spec on health, law or money (sensitive) goes out only with the
-- user's yes for that job (user_allowed); a later yes is a new row.
CREATE TABLE declassification (
    id           uuid PRIMARY KEY,
    input_id     uuid NOT NULL,  -- by value: the personal row the request came from (a capture, a source)
    input_label  label NOT NULL CHECK (input_label >= 'personal'),  -- a public input needs no declassifying
    spec         text NOT NULL CHECK (btrim(spec) <> '' AND spec IS NFC NORMALIZED),
    model        text NOT NULL CHECK (model <> ''),  -- the local model that wrote it, with its weights
    template     text NOT NULL CHECK (template ~ '^[a-z][a-z0-9_.]*@[0-9]+$'),  -- the prompt that asked for it
    sensitive    boolean NOT NULL,
    user_allowed boolean NOT NULL DEFAULT false,
    label        label NOT NULL DEFAULT 'public',
    recorded_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX declassification_input ON declassification (input_id);
CREATE TRIGGER declassification_append_only BEFORE UPDATE OR DELETE ON declassification
    FOR EACH ROW EXECUTE FUNCTION append_only('label');
CREATE TRIGGER declassification_append_only_whole BEFORE TRUNCATE ON declassification
    FOR EACH STATEMENT EXECUTE FUNCTION append_only();
CREATE TRIGGER declassification_never_falls BEFORE UPDATE ON declassification
    FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- ---- context packs (§5.5) ---------------------------------------------------------------

-- What a request is built from: rows of the store, in the order they are
-- rendered, each under the reference the answer cites it by ([S1], [P7]). A
-- pack names rows and holds no text of theirs: the text is read from the rows
-- when the pack is rendered, so a pack carries only what the store holds,
-- under the label the store gives it at that moment.
--
-- Its label is the greatest of its items', kept by the database as a
-- verdict's is by its evidence (m0001): an item raises it when it joins, and
-- an item's row raises it whenever that row's label rises.
CREATE TABLE context_pack (
    id          uuid PRIMARY KEY,
    budget      budget_class NOT NULL,
    budgets     jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(budgets) = 'object'),  -- tokens, by section
    prefix_hash text CHECK (prefix_hash ~ '^[0-9a-f]{64}$'),  -- BLAKE3 of the static prefix, once rendered (§6.1)
    label       label NOT NULL DEFAULT 'public',
    recorded_at timestamptz NOT NULL DEFAULT now()
);
-- Never changed (but for its label's rises); deleted with what used it.
CREATE TRIGGER context_pack_never_changes BEFORE UPDATE ON context_pack
    FOR EACH ROW EXECUTE FUNCTION append_only('label');
CREATE TRIGGER context_pack_never_falls BEFORE UPDATE ON context_pack
    FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- One row of a pack: a node (a source, an entity, a proposition, a fact of the
-- user's...), a segment, or a declassified spec. Exactly one of the three.
-- Deleting the row deletes the item; its pack's label stays as it was.
CREATE TABLE context_pack_item (
    pack_id             uuid NOT NULL REFERENCES context_pack ON DELETE CASCADE,
    ordinal             smallint NOT NULL CHECK (ordinal >= 0),  -- the order of rendering, across sections
    section             text NOT NULL CHECK (section ~ '^[a-z][a-z_]*$'),  -- evidence, user, exemplars, ...
    ref                 text NOT NULL CHECK (ref ~ '^[A-Z][0-9]+$'),  -- what an answer cites it by
    node_id             uuid REFERENCES node ON DELETE CASCADE,
    segment_id          uuid REFERENCES segment ON DELETE CASCADE,
    declassification_id uuid REFERENCES declassification ON DELETE RESTRICT,
    PRIMARY KEY (pack_id, ordinal),
    CONSTRAINT context_pack_item_ref_once UNIQUE (pack_id, ref),
    CONSTRAINT context_pack_item_names_one_row CHECK (num_nonnulls(node_id, segment_id, declassification_id) = 1)
);
CREATE INDEX context_pack_item_node ON context_pack_item (node_id) WHERE node_id IS NOT NULL;
CREATE INDEX context_pack_item_segment ON context_pack_item (segment_id) WHERE segment_id IS NOT NULL;
CREATE INDEX context_pack_item_declassification ON context_pack_item (declassification_id)
    WHERE declassification_id IS NOT NULL;
CREATE TRIGGER context_pack_item_never_changes BEFORE UPDATE ON context_pack_item
    FOR EACH ROW EXECUTE FUNCTION append_only();
CREATE TRIGGER context_pack_item_raises_by_node AFTER INSERT ON context_pack_item
    FOR EACH ROW WHEN (NEW.node_id IS NOT NULL)
    EXECUTE FUNCTION evidence_raises('context_pack', 'pack_id', 'node', 'node_id');
CREATE TRIGGER context_pack_item_raises_by_segment AFTER INSERT ON context_pack_item
    FOR EACH ROW WHEN (NEW.segment_id IS NOT NULL)
    EXECUTE FUNCTION evidence_raises('context_pack', 'pack_id', 'segment', 'segment_id');
CREATE TRIGGER context_pack_item_raises_by_declassification AFTER INSERT ON context_pack_item
    FOR EACH ROW WHEN (NEW.declassification_id IS NOT NULL)
    EXECUTE FUNCTION evidence_raises('context_pack', 'pack_id', 'declassification', 'declassification_id');
CREATE TRIGGER node_raises_context_packs AFTER UPDATE ON node FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('context_pack_item', 'node_id', 'pack_id', 'context_pack');
CREATE TRIGGER segment_raises_context_packs AFTER UPDATE ON segment FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('context_pack_item', 'segment_id', 'pack_id', 'context_pack');
CREATE TRIGGER declassification_raises_context_packs AFTER UPDATE ON declassification
    FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('context_pack_item', 'declassification_id', 'pack_id', 'context_pack');

-- ---- the hosted switch (lock 4) -----------------------------------------------------------

-- Every flip of the switch that stops hosted calls, the latest of which holds.
-- With none yet, hosted calls are as the settings have them ([hosted]).
CREATE TABLE hosted_switch (
    id          uuid PRIMARY KEY,
    stopped     boolean NOT NULL,  -- true: no hosted request leaves the box
    actor       text NOT NULL CHECK (actor <> ''),  -- 'user', or the component and its version
    reason      text NOT NULL DEFAULT '',
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()  -- the moment, not the transaction's start
);
CREATE INDEX hosted_switch_latest ON hosted_switch (recorded_at DESC, id DESC);
CREATE TRIGGER hosted_switch_append_only BEFORE UPDATE OR DELETE ON hosted_switch
    FOR EACH ROW EXECUTE FUNCTION append_only();
CREATE TRIGGER hosted_switch_append_only_whole BEFORE TRUNCATE ON hosted_switch
    FOR EACH STATEMENT EXECUTE FUNCTION append_only();

-- ---- the hosted audit (locks 3 and 4) -----------------------------------------------------

-- Every request that leaves the box, written and committed before it is sent:
-- a request without its row is never sent. It holds the request exactly, as
-- the bytes that go out, with what they were made from: the task, the
-- template, the pack, and each of the pack's items with the label it had. The
-- nightly privacy replay renders each row again from these and compares.
CREATE TABLE hosted_audit (
    id               uuid PRIMARY KEY,
    run_id           text CHECK (run_id <> ''),  -- the workflow run, when there is one
    task             text NOT NULL CHECK (task ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$'),
    template         text NOT NULL CHECK (template ~ '^[a-z][a-z0-9_.]*@[0-9]+$'),
    pack_id          uuid NOT NULL,  -- by value: a pack may go, its record stays
    items            jsonb NOT NULL CHECK (jsonb_typeof(items) = 'array'),  -- filled by the database
    url              text NOT NULL CHECK (url ~ '^https://'),
    model            text NOT NULL CHECK (model <> ''),
    body             text NOT NULL CHECK (jsonb_typeof(body::jsonb) = 'object'),  -- the bytes sent, as UTF-8
    body_hash        text NOT NULL CHECK (body_hash ~ '^[0-9a-f]{64}$'),  -- their BLAKE3
    reserved_dollars numeric(12, 6) NOT NULL CHECK (reserved_dollars >= 0),  -- the most it can cost
    ceiling_dollars  numeric(12, 6) NOT NULL CHECK (ceiling_dollars >= 0),  -- what 24 hours may cost
    spent_dollars    numeric(12, 6) NOT NULL CHECK (spent_dollars >= 0),  -- filled: what the 24 hours before cost
    recorded_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX hosted_audit_recorded_at ON hosted_audit (recorded_at);
CREATE TRIGGER hosted_audit_append_only BEFORE UPDATE OR DELETE ON hosted_audit
    FOR EACH ROW EXECUTE FUNCTION append_only();
CREATE TRIGGER hosted_audit_append_only_whole BEFORE TRUNCATE ON hosted_audit
    FOR EACH STATEMENT EXECUTE FUNCTION append_only();

-- Admits a request to the record, or refuses it, which keeps it on the box.
-- The gateway checks all of this first; this is the check it cannot skip,
-- since without its row no request is sent. Each refusal has its own SQLSTATE,
-- of a class of Alfred's own ("AH": Alfred, hosted), which the gateway reads
-- as "run it locally", and anything else as a fault:
--   AH001  the switch is stopped;
--   AH002  the pack, or one of its items, is not public, or the pack is missing;
--   AH003  a sensitive spec, without the user's yes;
--   AH004  the 24 hours' ceiling would be passed.
-- Its reads see what other transactions committed before each of them (READ
-- COMMITTED, the gateway's level). It holds, until its transaction ends:
-- * an advisory lock, so that requests are admitted one at a time, and two
--   cannot both fit under the ceiling;
-- * a share lock on each row the pack names, then on the pack, so that no
--   label it read can rise before the row is committed. Rows first, pack
--   last: the order in which a rising label takes them, so the two never
--   wait on each other in a circle.
CREATE FUNCTION hosted_audit_admits() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    pack_label  label;
    all_public  boolean;
    unconsented boolean;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('alfred.hosted_audit'));

    IF coalesce((SELECT stopped FROM hosted_switch ORDER BY recorded_at DESC, id DESC LIMIT 1), false) THEN
        RAISE EXCEPTION 'hosted calls are stopped (hosted_switch)' USING ERRCODE = 'AH001';
    END IF;

    PERFORM 1 FROM node WHERE id IN (SELECT node_id FROM context_pack_item WHERE pack_id = NEW.pack_id)
        ORDER BY id FOR SHARE;
    PERFORM 1 FROM segment WHERE id IN (SELECT segment_id FROM context_pack_item WHERE pack_id = NEW.pack_id)
        ORDER BY id FOR SHARE;
    PERFORM 1 FROM declassification
        WHERE id IN (SELECT declassification_id FROM context_pack_item WHERE pack_id = NEW.pack_id)
        ORDER BY id FOR SHARE;
    SELECT label INTO pack_label FROM context_pack WHERE id = NEW.pack_id FOR SHARE;
    IF pack_label IS DISTINCT FROM 'public' THEN
        RAISE EXCEPTION 'context pack % is %: only a public pack leaves the box',
            NEW.pack_id, coalesce(pack_label::text, 'missing') USING ERRCODE = 'AH002';
    END IF;

    SELECT coalesce(jsonb_agg(jsonb_build_object(
               'ref', i.ref,
               'kind', CASE WHEN i.node_id IS NOT NULL THEN n.kind::text
                            WHEN i.segment_id IS NOT NULL THEN 'segment' ELSE 'declassification' END,
               'id', coalesce(i.node_id, i.segment_id, i.declassification_id),
               'label', coalesce(n.label, s.label, d.label)) ORDER BY i.ordinal), '[]'),
           coalesce(bool_and(coalesce(n.label, s.label, d.label) = 'public'), true),
           coalesce(bool_or(d.sensitive AND NOT d.user_allowed), false)
        INTO NEW.items, all_public, unconsented
        FROM context_pack_item i
        LEFT JOIN node n ON n.id = i.node_id
        LEFT JOIN segment s ON s.id = i.segment_id
        LEFT JOIN declassification d ON d.id = i.declassification_id
        WHERE i.pack_id = NEW.pack_id;
    IF NOT all_public THEN
        RAISE EXCEPTION 'context pack % holds an item that is not public: it stays on the box', NEW.pack_id
            USING ERRCODE = 'AH002';
    END IF;
    IF unconsented THEN
        RAISE EXCEPTION 'context pack % holds a sensitive spec the user has not allowed out', NEW.pack_id
            USING ERRCODE = 'AH003';
    END IF;

    -- A request settled (its model_call written) counts what it cost; one not
    -- settled yet, or never (a crash), counts the most it could have.
    SELECT coalesce(sum(coalesce(c.dollars, a.reserved_dollars)), 0) INTO NEW.spent_dollars
        FROM hosted_audit a LEFT JOIN model_call c ON c.audit_id = a.id
        WHERE a.recorded_at > now() - interval '24 hours';
    IF NEW.spent_dollars + NEW.reserved_dollars > NEW.ceiling_dollars THEN
        RAISE EXCEPTION 'the hosted budget is spent: $% of $% in 24 hours, and this may cost $%',
            NEW.spent_dollars, NEW.ceiling_dollars, NEW.reserved_dollars USING ERRCODE = 'AH004';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER hosted_audit_admits BEFORE INSERT ON hosted_audit FOR EACH ROW EXECUTE FUNCTION hosted_audit_admits();

-- ---- the model calls ---------------------------------------------------------------------------

-- Every call the gateway answered or refused: what it was, how it ended, what
-- it took and cost; never what it said. Kept 12 months (§5.3). A hosted call
-- that went out names its audit row, and says what it cost.
CREATE TABLE model_call (
    id                uuid PRIMARY KEY,
    run_id            text CHECK (run_id <> ''),
    task              text NOT NULL CHECK (task ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$'),
    budget            budget_class NOT NULL,
    engine            engine NOT NULL,
    model             text NOT NULL CHECK (model <> ''),
    weights           text NOT NULL DEFAULT '',  -- the weights' pinned name or hash, where known
    audit_id          uuid UNIQUE REFERENCES hosted_audit ON DELETE RESTRICT,
    memo_hit          boolean NOT NULL DEFAULT false,  -- answered from the run's memo: nothing was sent
    streamed          boolean NOT NULL DEFAULT false,
    outcome           call_outcome NOT NULL,
    finish_reason     text,  -- the engine's: stop, length, tool_calls
    error             text,  -- the gateway's own words: never an engine's, which may quote the request
    prompt_tokens     integer NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens integer NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    cached_tokens     integer CHECK (cached_tokens >= 0),
    dollars           numeric(12, 6) CHECK (dollars >= 0),
    first_token_ms    integer CHECK (first_token_ms >= 0),
    total_ms          integer NOT NULL CHECK (total_ms >= 0),
    started_at        timestamptz NOT NULL,
    CONSTRAINT model_call_error_unless_answered CHECK ((outcome = 'answered') = (error IS NULL)),
    CONSTRAINT model_call_hosted_went_out_audited CHECK (
        engine = 'local' OR memo_hit OR outcome = 'refused' OR audit_id IS NOT NULL),
    CONSTRAINT model_call_refused_never_went_out CHECK (outcome <> 'refused' OR audit_id IS NULL),
    CONSTRAINT model_call_audit_is_hosted CHECK (audit_id IS NULL OR engine = 'hosted'),
    CONSTRAINT model_call_out_is_costed CHECK (audit_id IS NULL OR dollars IS NOT NULL),
    CONSTRAINT model_call_only_hosted_costs CHECK (dollars IS NULL OR engine = 'hosted'),
    CONSTRAINT model_call_memo_is_free CHECK (
        NOT memo_hit OR (audit_id IS NULL AND prompt_tokens = 0 AND completion_tokens = 0))
);
CREATE INDEX model_call_run ON model_call (run_id) WHERE run_id IS NOT NULL;
CREATE INDEX model_call_started_at ON model_call (started_at);
CREATE TRIGGER model_call_never_changes BEFORE UPDATE ON model_call FOR EACH ROW EXECUTE FUNCTION append_only();

-- ---- the call memo (ADR-0020) ------------------------------------------------------------------

-- The answers of one workflow run, by the key of the call that asked
-- (BLAKE3 of the weights, engine, template, parameters, messages and seed).
-- DBOS's checkpoints say which steps are done; the memo replays the calls
-- inside the step that was not, so a resumed step asks nothing twice. Deleted
-- with its run. Labelled secret unless the call's pack says less: an answer
-- is at most as public as what was asked.
CREATE TABLE call_memo (
    run_id      text NOT NULL CHECK (run_id <> ''),
    key         text NOT NULL CHECK (key ~ '^[0-9a-f]{64}$'),
    response    jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
    label       label NOT NULL DEFAULT 'secret',
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, key)
);
CREATE INDEX call_memo_recorded_at ON call_memo (recorded_at);
CREATE TRIGGER call_memo_never_changes BEFORE UPDATE ON call_memo FOR EACH ROW EXECUTE FUNCTION append_only();
