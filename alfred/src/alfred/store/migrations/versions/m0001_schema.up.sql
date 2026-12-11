-- m0001: Alfred's first schema (A2). The tables of the four tiers' Postgres
-- side (docs/plan.md, §5): sources and what was made of them (T1), the graph
-- of entities, propositions and who asserted them (T2), the user model (T3),
-- and the ops log; with the sensitivity labels that the database itself keeps
-- (docs/adr/A017-labels-in-the-database.md).
--
-- Ids are UUIDv7, made by Alfred before a row is written (alfred.core.ids).
-- Every time is a timestamptz. "recorded_at" and "expired_at" are system time:
-- when Alfred came to hold a row, and when it stopped holding it; a row is
-- never edited into a new meaning, but expired and replaced. Texts are NFC.

-- ---- extensions ----------------------------------------------------------------

-- vector is not a trusted extension: a superuser creates it with the database
-- (deploy/compose/postgres/initdb), and this line is then a no-op. The
-- database's owner may create the two trusted ones itself.
CREATE EXTENSION IF NOT EXISTS vector;      -- halfvec, HNSW
CREATE EXTENSION IF NOT EXISTS btree_gist;  -- = on uuid and text inside a GiST exclusion
CREATE EXTENSION IF NOT EXISTS pg_trgm;     -- trigram similarity of names

-- ---- vocabularies ----------------------------------------------------------------

-- In this order: an enum compares by its order, so public < personal < secret,
-- and GREATEST() of labels is the most sensitive (alfred.core.labels).
CREATE TYPE label AS ENUM ('public', 'personal', 'secret');

CREATE TYPE node_kind AS ENUM ('user', 'source', 'entity', 'proposition', 'user_fact', 'decision');
CREATE TYPE source_kind AS ENUM (
    'web', 'pdf', 'epub', 'document', 'youtube', 'short_video', 'podcast', 'voice_note', 'screenshot', 'note', 'chat');
CREATE TYPE source_status AS ENUM ('captured', 'ingesting', 'ready', 'failed');
CREATE TYPE capture_via AS ENUM ('shortcut', 'pwa', 'extension', 'voice');
CREATE TYPE artifact_kind AS ENUM ('original', 'audio', 'captions', 'transcript', 'markdown', 'keyframe', 'ocr');
CREATE TYPE entity_type AS ENUM ('person', 'concept', 'work', 'organization', 'tool_method', 'place_event');
CREATE TYPE assigner AS ENUM ('exact', 'auto', 'llm', 'user');
CREATE TYPE proposition_kind AS ENUM (
    'factual', 'causal', 'normative', 'prediction', 'definition', 'recommendation', 'anecdote', 'opinion');
CREATE TYPE stance AS ENUM ('asserts', 'denies', 'reports', 'questions');
CREATE TYPE modality AS ENUM ('asserted', 'hedged', 'reported', 'questioned');
CREATE TYPE verdict_value AS ENUM ('supported', 'contested', 'unsupported', 'unverifiable');
CREATE TYPE value_type AS ENUM ('text', 'number', 'time', 'node');
CREATE TYPE relation_type AS ENUM (
    'supports', 'contradicts', 'refines', 'applied_to', 'mental_model_of', 'about', 'authored_by');
CREATE TYPE relation_status AS ENUM ('proposed', 'active', 'rejected');
CREATE TYPE fact_kind AS ENUM (
    'goal', 'project', 'value', 'preference', 'habit', 'constraint', 'relationship', 'state', 'skill', 'hardware',
    'biography');
CREATE TYPE fact_status AS ENUM ('active', 'archived');
CREATE TYPE operation AS ENUM ('merge', 'split', 'correct', 'reject', 'confirm', 'label');

-- ---- the rules of labels -----------------------------------------------------------
--
-- A row's label is at least the label of every row it derives from; it only
-- rises; and when it rises, every row derived from it rises too. Three
-- mechanisms keep these rules, each the simplest that can:
--
-- * A row with one parent of a kind (a segment, in its artifact) holds a copy
--   of the parent's label in its foreign key, (artifact_id, artifact_label),
--   which ON UPDATE CASCADE keeps current. Its "<table>_takes_parents_labels"
--   trigger (function "<table>_inherit") fills the copy when the row is made or
--   moved, and raises the row's own label to it, then and on every cascade; a
--   CHECK (label >= artifact_label) stands behind the trigger, and holds even
--   if the trigger is dropped. A row that is only its parent's (an embedding)
--   has no label of its own: its label is the copy.
-- * A row derived from many (a verdict, from its evidence) is raised by its
--   link table: a new link raises it to the cited row's label, and a cited row
--   whose label rises raises every row it is cited by.
-- * A graph node keeps its label on node. Each facet (source, entity, ...) holds
--   it in its (id, node_kind, label) key to node, so a node's label is changed
--   in one place, and flows from there.
--
-- Lowering a label is refused everywhere. Declassification is its own path
-- (§11.1, lock 2), and it never edits a label: it writes a new, public spec.
--
-- The order of the triggers matters, and Postgres fires a table's triggers for
-- one event in the alphabetical order of their names: "<table>_never_falls"
-- before "<table>_takes_parents_labels". So an UPDATE that lowers a label is
-- refused as asked, before raising the row to its floor could make it a quiet
-- no-op (tests/test_labels_in_the_database.py, test_a_label_never_falls).

-- Refuses to lower a label.
CREATE FUNCTION label_never_falls() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.label < OLD.label THEN
        RAISE EXCEPTION 'a label in % may rise, never fall: % to %', TG_TABLE_NAME, OLD.label, NEW.label
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- A facet makes its node, with its kind and label.
CREATE FUNCTION facet_makes_its_node() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO node (id, kind, label) VALUES (NEW.id, NEW.node_kind, NEW.label);
    RETURN NEW;
END $$;

-- And takes it along when it goes. (Deleting the node deletes the facet, by its key.)
CREATE FUNCTION facet_takes_its_node() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM node WHERE id = OLD.id;
    RETURN NULL;
END $$;

-- A facet's label is its node's: changed on node, it arrives by cascade. Said
-- plainly here, rather than as the foreign key's complaint.
CREATE FUNCTION facet_label_is_its_nodes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.label IS DISTINCT FROM (SELECT label FROM node WHERE id = NEW.id) THEN
        RAISE EXCEPTION 'the label of a % is its node''s: update node, and it follows', TG_TABLE_NAME
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- A new link to evidence raises the row it supports to the evidence's label.
-- TG_ARGV: the supported table, the link's column naming it, the cited table,
-- the link's column naming that.
CREATE FUNCTION evidence_raises() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    link jsonb := to_jsonb(NEW);
BEGIN
    EXECUTE format(
        'UPDATE %I AS supported SET label = cited.label FROM %I AS cited '
        'WHERE supported.id = $1 AND cited.id = $2 AND supported.label < cited.label',
        TG_ARGV[0], TG_ARGV[2])
        USING (link ->> TG_ARGV[1])::uuid, (link ->> TG_ARGV[3])::uuid;
    RETURN NULL;
END $$;

-- A cited row whose label rose raises every row its links support.
-- TG_ARGV: the link table, its column naming the cited row, its column naming
-- the supported row, the supported table.
CREATE FUNCTION evidence_rises() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE format(
        'UPDATE %I AS supported SET label = $1 FROM %I AS link '
        'WHERE link.%I = $2 AND supported.id = link.%I AND supported.label < $1',
        TG_ARGV[3], TG_ARGV[0], TG_ARGV[1], TG_ARGV[2])
        USING NEW.label, NEW.id;
    RETURN NULL;
END $$;

-- Refuses every change but a rise of the labels named, which cascades make;
-- and every delete. TG_ARGV: the columns a cascade may raise.
CREATE FUNCTION append_only() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    labels text[] := coalesce(TG_ARGV, '{}');  -- never NULL: jsonb - NULL would hide every change
BEGIN
    IF TG_OP = 'DELETE' OR TG_OP = 'TRUNCATE' THEN
        RAISE EXCEPTION '% is append-only: its rows are never deleted', TG_TABLE_NAME
            USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - labels) IS DISTINCT FROM (to_jsonb(OLD) - labels) THEN
        RAISE EXCEPTION '% is append-only: its rows are never changed', TG_TABLE_NAME
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

-- ---- nodes ---------------------------------------------------------------------------

-- Every vertex of the graph, whatever its kind: what relations, attributes and
-- speakers point at. There is one 'user' node: the person Alfred serves.
CREATE TABLE node (
    id          uuid PRIMARY KEY,
    kind        node_kind NOT NULL,
    label       label NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT node_key_with_label UNIQUE (id, label),
    CONSTRAINT node_key_with_kind_and_label UNIQUE (id, kind, label),
    CONSTRAINT node_personal_kinds CHECK (kind NOT IN ('user', 'user_fact', 'decision') OR label >= 'personal')
);
CREATE UNIQUE INDEX node_one_user ON node (kind) WHERE kind = 'user';
CREATE TRIGGER node_never_falls BEFORE UPDATE ON node FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- ---- T1: sources and what was made of them -----------------------------------------

-- What was captured: a page, a paper, a video, a voice note. Its label comes
-- from where it came from: public for a public URL, personal for a note.
CREATE TABLE source (
    id            uuid PRIMARY KEY,
    node_kind     node_kind NOT NULL DEFAULT 'source' CHECK (node_kind = 'source'),
    label         label NOT NULL,
    kind          source_kind NOT NULL,
    uri           text,
    canonical_uri text UNIQUE,  -- the form two captures of one thing share: the key that dedups them
    title         text,
    authors       text[] NOT NULL DEFAULT '{}',
    published_at  timestamptz,
    status        source_status NOT NULL DEFAULT 'captured',
    original_key  text UNIQUE CHECK (original_key ~ '^[0-9a-f]{64}$'),  -- the vault key of a file captured whole
    recorded_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT source_key_with_label UNIQUE (id, label),
    FOREIGN KEY (id, node_kind, label) REFERENCES node (id, kind, label) ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE TRIGGER source_makes_its_node BEFORE INSERT ON source FOR EACH ROW EXECUTE FUNCTION facet_makes_its_node();
CREATE TRIGGER source_takes_its_node AFTER DELETE ON source FOR EACH ROW EXECUTE FUNCTION facet_takes_its_node();
CREATE TRIGGER source_label_is_its_nodes BEFORE UPDATE ON source
    FOR EACH ROW WHEN (NEW.label IS DISTINCT FROM OLD.label) EXECUTE FUNCTION facet_label_is_its_nodes();

-- A source's strong ids: ('doi', '10.1145/...'), ('arxiv', '2401.12345'),
-- ('youtube', 'dQw4w9WgXcQ'), ('isbn', '9780...'). Each names one source.
CREATE TABLE source_identifier (
    scheme      text NOT NULL CHECK (scheme ~ '^[a-z][a-z0-9_]*$'),
    value       text NOT NULL CHECK (value <> ''),
    source_id   uuid NOT NULL,
    label       label NOT NULL,  -- the source's
    PRIMARY KEY (scheme, value),
    FOREIGN KEY (source_id, label) REFERENCES source (id, label) ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE INDEX source_identifier_source ON source_identifier (source_id);
CREATE FUNCTION source_identifier_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.label := (SELECT label FROM source WHERE id = NEW.source_id);
    RETURN NEW;
END $$;
CREATE TRIGGER source_identifier_takes_parents_labels BEFORE INSERT ON source_identifier
    FOR EACH ROW EXECUTE FUNCTION source_identifier_inherit();

-- The act of capturing: who shared what, from where, when, and what they said
-- with it ("check if he's bullshitting"). Always personal: it is the user's.
CREATE TABLE capture (
    id           uuid PRIMARY KEY,
    source_id    uuid NOT NULL,
    source_label label NOT NULL,
    via          capture_via NOT NULL,
    device       text NOT NULL,
    instruction  text,
    captured_at  timestamptz NOT NULL,
    label        label NOT NULL DEFAULT 'personal',
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (source_id, source_label) REFERENCES source (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT capture_is_personal CHECK (label >= 'personal'),
    CONSTRAINT capture_label_floor CHECK (label >= source_label)
);
CREATE INDEX capture_source ON capture (source_id);
CREATE INDEX capture_captured_at ON capture (captured_at);
CREATE FUNCTION capture_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.source_id IS DISTINCT FROM OLD.source_id THEN
        NEW.source_label := (SELECT label FROM source WHERE id = NEW.source_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.source_label);
    RETURN NEW;
END $$;
CREATE TRIGGER capture_takes_parents_labels BEFORE INSERT OR UPDATE ON capture FOR EACH ROW EXECUTE FUNCTION capture_inherit();
CREATE TRIGGER capture_never_falls BEFORE UPDATE ON capture FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- A file made from a source and kept in the vault: the original, its audio,
-- captions, transcript, Markdown, keyframes, OCR. Immutable, as the vault is.
CREATE TABLE artifact (
    id           uuid PRIMARY KEY,
    source_id    uuid NOT NULL,
    source_label label NOT NULL,
    kind         artifact_kind NOT NULL,
    vault_key    text NOT NULL CHECK (vault_key ~ '^[0-9a-f]{64}$'),
    mime         text NOT NULL CHECK (mime ~ '^[a-z]+/[^\s]+$'),
    size         bigint NOT NULL CHECK (size >= 0),
    produced_by  text NOT NULL CHECK (produced_by <> ''),  -- the tool and its version: "yt-dlp@2026.11.20"
    label        label NOT NULL DEFAULT 'public',
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT artifact_key_with_label UNIQUE (id, label),
    CONSTRAINT artifact_once_per_source UNIQUE (source_id, kind, vault_key),
    FOREIGN KEY (source_id, source_label) REFERENCES source (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT artifact_label_floor CHECK (label >= source_label)
);
CREATE FUNCTION artifact_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.source_id IS DISTINCT FROM OLD.source_id THEN
        NEW.source_label := (SELECT label FROM source WHERE id = NEW.source_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.source_label);
    RETURN NEW;
END $$;
CREATE TRIGGER artifact_takes_parents_labels BEFORE INSERT OR UPDATE ON artifact FOR EACH ROW EXECUTE FUNCTION artifact_inherit();
CREATE TRIGGER artifact_never_falls BEFORE UPDATE ON artifact FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- A span of an artifact's text: the unit of retrieval and of citation. Its
-- text is exactly the artifact's text from position_start to position_end, in
-- code points (a W3C TextPositionSelector); prefix and suffix make it a
-- TextQuoteSelector too. A media fragment (t=) and a page anchor it further.
CREATE TABLE segment (
    id             uuid PRIMARY KEY,
    artifact_id    uuid NOT NULL,
    artifact_label label NOT NULL,
    ordinal        integer NOT NULL CHECK (ordinal >= 0),
    text           text NOT NULL CHECK (text <> '' AND text IS NFC NORMALIZED),
    tsv            tsvector NOT NULL GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    position_start integer NOT NULL CHECK (position_start >= 0),
    position_end   integer NOT NULL,
    quote_prefix   text NOT NULL DEFAULT '',
    quote_suffix   text NOT NULL DEFAULT '',
    media_start    numeric(12, 3) CHECK (media_start >= 0),  -- seconds
    media_end      numeric(12, 3),
    page           integer CHECK (page >= 1),
    speaker        text,
    label          label NOT NULL DEFAULT 'public',
    recorded_at    timestamptz NOT NULL DEFAULT now(),
    expired_at     timestamptz,
    CONSTRAINT segment_key_with_label UNIQUE (id, label),
    FOREIGN KEY (artifact_id, artifact_label) REFERENCES artifact (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT segment_position_is_the_text CHECK (position_end - position_start = char_length(text)),
    CONSTRAINT segment_media_in_order CHECK (media_end >= media_start),
    CONSTRAINT segment_label_floor CHECK (label >= artifact_label)
);
CREATE INDEX segment_artifact ON segment (artifact_id);
CREATE UNIQUE INDEX segment_ordinal ON segment (artifact_id, ordinal) WHERE expired_at IS NULL;
CREATE INDEX segment_tsv ON segment USING gin (tsv);
CREATE FUNCTION segment_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.artifact_id IS DISTINCT FROM OLD.artifact_id THEN
        NEW.artifact_label := (SELECT label FROM artifact WHERE id = NEW.artifact_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.artifact_label);
    RETURN NEW;
END $$;
CREATE TRIGGER segment_takes_parents_labels BEFORE INSERT OR UPDATE ON segment FOR EACH ROW EXECUTE FUNCTION segment_inherit();
CREATE TRIGGER segment_never_falls BEFORE UPDATE ON segment FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- The embedding models, each at one dimension: a model truncated to fewer
-- (Matryoshka) is another row. Embeddings are kept per model, so that a new
-- model can be filled beside the old before it replaces it. Each model gets
-- its own HNSW indexes when it is registered (alfred.store.embeddings).
CREATE TABLE embedding_model (
    id          smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL CHECK (name <> ''),
    revision    text NOT NULL CHECK (revision <> ''),  -- the weights' hash: what was actually run
    dims        smallint NOT NULL CHECK (dims BETWEEN 1 AND 4000),  -- 4000: HNSW's limit on halfvec
    recorded_at timestamptz NOT NULL DEFAULT now(),
    retired_at  timestamptz,
    CONSTRAINT embedding_model_once UNIQUE (name, revision, dims),
    CONSTRAINT embedding_model_key_with_dims UNIQUE (id, dims)
);

-- ---- T2: the graph -------------------------------------------------------------------

-- A person, concept, work, organization, tool or method, place or event. Its
-- label is that of what it was first found in: a person met in a private note
-- is personal, and is never merged with a public one (§5.4).
CREATE TABLE entity (
    id           uuid PRIMARY KEY,
    node_kind    node_kind NOT NULL DEFAULT 'entity' CHECK (node_kind = 'entity'),
    label        label NOT NULL,
    type         entity_type NOT NULL,
    name         text NOT NULL CHECK (btrim(name) <> '' AND name IS NFC NORMALIZED),
    description  text NOT NULL DEFAULT '',
    wikidata_qid text CHECK (wikidata_qid ~ '^Q[1-9][0-9]*$'),
    salience     real NOT NULL DEFAULT 0 CHECK (salience >= 0),
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    expired_at   timestamptz,
    CONSTRAINT entity_key_with_label UNIQUE (id, label),
    FOREIGN KEY (id, node_kind, label) REFERENCES node (id, kind, label) ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE UNIQUE INDEX entity_wikidata ON entity (wikidata_qid) WHERE wikidata_qid IS NOT NULL AND expired_at IS NULL;
CREATE TRIGGER entity_makes_its_node BEFORE INSERT ON entity FOR EACH ROW EXECUTE FUNCTION facet_makes_its_node();
CREATE TRIGGER entity_takes_its_node AFTER DELETE ON entity FOR EACH ROW EXECUTE FUNCTION facet_takes_its_node();
CREATE TRIGGER entity_label_is_its_nodes BEFORE UPDATE ON entity
    FOR EACH ROW WHEN (NEW.label IS DISTINCT FROM OLD.label) EXECUTE FUNCTION facet_label_is_its_nodes();

-- Every name an entity goes by, its own included, with its folded form
-- (alfred_native.text.fold): what entity resolution blocks on, exactly or by
-- trigrams. An alias has its own label: one learned from a private note is
-- personal, though the entity it names is public.
CREATE TABLE entity_alias (
    entity_id    uuid NOT NULL,
    entity_label label NOT NULL,
    alias        text NOT NULL CHECK (btrim(alias) <> '' AND alias IS NFC NORMALIZED),
    folded       text NOT NULL CHECK (folded <> ''),
    label        label NOT NULL DEFAULT 'public',
    PRIMARY KEY (entity_id, alias),
    FOREIGN KEY (entity_id, entity_label) REFERENCES entity (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT entity_alias_label_floor CHECK (label >= entity_label)
);
CREATE INDEX entity_alias_folded ON entity_alias (folded);
CREATE INDEX entity_alias_trigrams ON entity_alias USING gin (folded gin_trgm_ops);
CREATE FUNCTION entity_alias_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.entity_id IS DISTINCT FROM OLD.entity_id THEN
        NEW.entity_label := (SELECT label FROM entity WHERE id = NEW.entity_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.entity_label);
    RETURN NEW;
END $$;
CREATE TRIGGER entity_alias_takes_parents_labels BEFORE INSERT OR UPDATE ON entity_alias
    FOR EACH ROW EXECUTE FUNCTION entity_alias_inherit();
CREATE TRIGGER entity_alias_never_falls BEFORE UPDATE ON entity_alias FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- Where a segment names something, and which entity it was found to be: the
-- unit entity resolution assigns, and may reassign (a merge, a split).
CREATE TABLE mention (
    id            uuid PRIMARY KEY,
    segment_id    uuid NOT NULL,
    segment_label label NOT NULL,
    surface       text NOT NULL CHECK (surface <> ''),
    span_start    integer NOT NULL CHECK (span_start >= 0),  -- code points, in the segment's text
    span_end      integer NOT NULL,
    entity_id     uuid,  -- none until resolved
    entity_label  label,
    assigned_by   assigner,
    score         real CHECK (score BETWEEN 0 AND 1),
    label         label NOT NULL DEFAULT 'public',
    recorded_at   timestamptz NOT NULL DEFAULT now(),
    expired_at    timestamptz,
    FOREIGN KEY (segment_id, segment_label) REFERENCES segment (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (entity_id, entity_label) REFERENCES entity (id, label) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT mention_span_is_the_surface CHECK (span_end - span_start = char_length(surface)),
    CONSTRAINT mention_resolved_whole CHECK (
        (entity_id IS NULL) = (entity_label IS NULL) AND (entity_id IS NULL) = (assigned_by IS NULL)),
    CONSTRAINT mention_label_floor CHECK (label >= segment_label AND label >= entity_label)  -- NULL: no entity yet
);
CREATE INDEX mention_segment ON mention (segment_id);
CREATE INDEX mention_entity ON mention (entity_id);
CREATE FUNCTION mention_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.segment_id IS DISTINCT FROM OLD.segment_id THEN
        NEW.segment_label := (SELECT label FROM segment WHERE id = NEW.segment_id);
    END IF;
    IF TG_OP = 'INSERT' OR NEW.entity_id IS DISTINCT FROM OLD.entity_id THEN
        NEW.entity_label := (SELECT label FROM entity WHERE id = NEW.entity_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.segment_label, NEW.entity_label);
    RETURN NEW;
END $$;
CREATE TRIGGER mention_takes_parents_labels BEFORE INSERT OR UPDATE ON mention FOR EACH ROW EXECUTE FUNCTION mention_inherit();
CREATE TRIGGER mention_never_falls BEFORE UPDATE ON mention FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- What is said, whoever says it: "creatine improves cognition", one row for
-- every source that says it. Its label is that of the text it was first
-- written from; an assertion of it may be more sensitive, never less.
CREATE TABLE proposition (
    id          uuid PRIMARY KEY,
    node_kind   node_kind NOT NULL DEFAULT 'proposition' CHECK (node_kind = 'proposition'),
    label       label NOT NULL,
    kind        proposition_kind NOT NULL,
    statement   text NOT NULL CHECK (btrim(statement) <> '' AND statement IS NFC NORMALIZED),
    tsv         tsvector NOT NULL GENERATED ALWAYS AS (to_tsvector('english', statement)) STORED,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    expired_at  timestamptz,
    CONSTRAINT proposition_key_with_label UNIQUE (id, label),
    FOREIGN KEY (id, node_kind, label) REFERENCES node (id, kind, label) ON UPDATE CASCADE ON DELETE CASCADE
);
CREATE INDEX proposition_tsv ON proposition USING gin (tsv);
CREATE TRIGGER proposition_makes_its_node BEFORE INSERT ON proposition
    FOR EACH ROW EXECUTE FUNCTION facet_makes_its_node();
CREATE TRIGGER proposition_takes_its_node AFTER DELETE ON proposition
    FOR EACH ROW EXECUTE FUNCTION facet_takes_its_node();
CREATE TRIGGER proposition_label_is_its_nodes BEFORE UPDATE ON proposition
    FOR EACH ROW WHEN (NEW.label IS DISTINCT FROM OLD.label) EXECUTE FUNCTION facet_label_is_its_nodes();

-- Someone asserting a proposition: who (an entity, or the user), where (the
-- segment and the verified quote in it), when, about which time, and how
-- (stance, modality). Two sources that disagree are two assertions: neither
-- invalidates the other.
CREATE TABLE assertion (
    id                uuid PRIMARY KEY,
    proposition_id    uuid NOT NULL,
    proposition_label label NOT NULL,
    speaker_id        uuid NOT NULL,
    speaker_kind      node_kind NOT NULL CHECK (speaker_kind IN ('entity', 'user')),
    speaker_label     label NOT NULL,
    segment_id        uuid NOT NULL,
    segment_label     label NOT NULL,
    quote_exact       text NOT NULL CHECK (quote_exact <> ''),
    quote_prefix      text NOT NULL DEFAULT '',
    quote_suffix      text NOT NULL DEFAULT '',
    quote_start       integer NOT NULL CHECK (quote_start >= 0),  -- code points, in the segment's text
    quote_end         integer NOT NULL,
    stance            stance NOT NULL,
    modality          modality NOT NULL,
    asserted_at       timestamptz,
    about_time        tstzrange,
    confidence        real CHECK (confidence BETWEEN 0 AND 1),
    label             label NOT NULL DEFAULT 'public',
    recorded_at       timestamptz NOT NULL DEFAULT now(),
    expired_at        timestamptz,
    CONSTRAINT assertion_key_with_label UNIQUE (id, label),
    FOREIGN KEY (proposition_id, proposition_label) REFERENCES proposition (id, label)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (speaker_id, speaker_kind, speaker_label) REFERENCES node (id, kind, label)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (segment_id, segment_label) REFERENCES segment (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT assertion_quote_is_its_span CHECK (quote_end - quote_start = char_length(quote_exact)),
    CONSTRAINT assertion_label_floor CHECK (
        label >= proposition_label AND label >= speaker_label AND label >= segment_label)
);
CREATE INDEX assertion_proposition ON assertion (proposition_id);
CREATE INDEX assertion_speaker ON assertion (speaker_id);
CREATE INDEX assertion_segment ON assertion (segment_id);
CREATE FUNCTION assertion_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.proposition_id IS DISTINCT FROM OLD.proposition_id THEN
        NEW.proposition_label := (SELECT label FROM proposition WHERE id = NEW.proposition_id);
    END IF;
    IF TG_OP = 'INSERT' OR NEW.speaker_id IS DISTINCT FROM OLD.speaker_id THEN
        SELECT kind, label INTO NEW.speaker_kind, NEW.speaker_label FROM node WHERE id = NEW.speaker_id;
    END IF;
    IF TG_OP = 'INSERT' OR NEW.segment_id IS DISTINCT FROM OLD.segment_id THEN
        NEW.segment_label := (SELECT label FROM segment WHERE id = NEW.segment_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.proposition_label, NEW.speaker_label, NEW.segment_label);
    RETURN NEW;
END $$;
CREATE TRIGGER assertion_takes_parents_labels BEFORE INSERT OR UPDATE ON assertion FOR EACH ROW EXECUTE FUNCTION assertion_inherit();
CREATE TRIGGER assertion_never_falls BEFORE UPDATE ON assertion FOR EACH ROW EXECUTE FUNCTION label_never_falls();

-- What a research run concluded about a proposition, and on what evidence.
-- Append-only: what Alfred concluded once stays on the record.
CREATE TABLE verdict (
    id                uuid PRIMARY KEY,
    proposition_id    uuid NOT NULL,
    proposition_label label NOT NULL,
    value             verdict_value NOT NULL,
    rationale         text NOT NULL CHECK (btrim(rationale) <> ''),
    label             label NOT NULL DEFAULT 'public',
    recorded_at       timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (proposition_id, proposition_label) REFERENCES proposition (id, label)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT verdict_label_floor CHECK (label >= proposition_label)
);
CREATE INDEX verdict_proposition ON verdict (proposition_id, recorded_at);
CREATE FUNCTION verdict_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.proposition_label := (SELECT label FROM proposition WHERE id = NEW.proposition_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.proposition_label);
    RETURN NEW;
END $$;
CREATE TRIGGER verdict_append_only BEFORE UPDATE OR DELETE ON verdict
    FOR EACH ROW EXECUTE FUNCTION append_only('label', 'proposition_label');
CREATE TRIGGER verdict_append_only_whole BEFORE TRUNCATE ON verdict
    FOR EACH STATEMENT EXECUTE FUNCTION append_only();
CREATE TRIGGER verdict_takes_parents_labels BEFORE INSERT OR UPDATE ON verdict FOR EACH ROW EXECUTE FUNCTION verdict_inherit();
CREATE TRIGGER verdict_never_falls BEFORE UPDATE ON verdict FOR EACH ROW EXECUTE FUNCTION label_never_falls();

CREATE TABLE verdict_evidence (
    verdict_id   uuid NOT NULL REFERENCES verdict ON DELETE RESTRICT,
    assertion_id uuid NOT NULL REFERENCES assertion ON DELETE RESTRICT,
    PRIMARY KEY (verdict_id, assertion_id)
);
CREATE INDEX verdict_evidence_assertion ON verdict_evidence (assertion_id);
CREATE TRIGGER verdict_evidence_append_only BEFORE UPDATE OR DELETE ON verdict_evidence
    FOR EACH ROW EXECUTE FUNCTION append_only();
CREATE TRIGGER verdict_evidence_append_only_whole BEFORE TRUNCATE ON verdict_evidence
    FOR EACH STATEMENT EXECUTE FUNCTION append_only();
CREATE TRIGGER verdict_evidence_raises AFTER INSERT ON verdict_evidence
    FOR EACH ROW EXECUTE FUNCTION evidence_raises('verdict', 'verdict_id', 'assertion', 'assertion_id');
CREATE TRIGGER assertion_raises_verdicts AFTER UPDATE ON assertion FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('verdict_evidence', 'assertion_id', 'verdict_id', 'verdict');

-- The predicates attributes may use. A functional one ("user.employer") has
-- one value at a time: a new value must close the old (attribute's EXCLUDE).
CREATE TABLE predicate (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$'),
    value_type  value_type NOT NULL,
    functional  boolean NOT NULL,
    description text NOT NULL CHECK (btrim(description) <> ''),
    CONSTRAINT predicate_key_with_shape UNIQUE (name, functional, value_type)
);

-- A fact about a node with a valid time: "the user's employer was Acme from
-- 2021 to 2024". The only place where something is invalidated: a functional
-- predicate's values may not overlap, so a new value must close the old one,
-- and to change the past, the old row is expired and replaced, never edited.
CREATE TABLE attribute (
    id               uuid PRIMARY KEY,
    subject_id       uuid NOT NULL,
    subject_label    label NOT NULL,
    predicate        text NOT NULL,
    functional       boolean NOT NULL,
    value_type       value_type NOT NULL,
    value_text       text,
    value_number     double precision,
    value_time       timestamptz,
    value_node_id    uuid,
    value_node_label label,
    valid            tstzrange NOT NULL CHECK (NOT isempty(valid)),
    label            label NOT NULL DEFAULT 'public',
    recorded_at      timestamptz NOT NULL DEFAULT now(),
    expired_at       timestamptz,
    CONSTRAINT attribute_key_with_label UNIQUE (id, label),
    FOREIGN KEY (subject_id, subject_label) REFERENCES node (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (predicate, functional, value_type) REFERENCES predicate (name, functional, value_type)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    FOREIGN KEY (value_node_id, value_node_label) REFERENCES node (id, label) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT attribute_one_value_of_its_type CHECK (
        num_nonnulls(value_text, value_number, value_time, value_node_id) = 1 AND
        CASE value_type
            WHEN 'text' THEN value_text IS NOT NULL
            WHEN 'number' THEN value_number IS NOT NULL
            WHEN 'time' THEN value_time IS NOT NULL
            WHEN 'node' THEN value_node_id IS NOT NULL
        END),
    CONSTRAINT attribute_node_value_whole CHECK ((value_node_id IS NULL) = (value_node_label IS NULL)),
    CONSTRAINT attribute_label_floor CHECK (label >= subject_label AND label >= value_node_label),  -- NULL: no node
    CONSTRAINT attribute_one_value_at_a_time
        EXCLUDE USING gist (subject_id WITH =, predicate WITH =, valid WITH &&) WHERE (functional AND expired_at IS NULL)
);
CREATE INDEX attribute_subject ON attribute (subject_id, predicate);
CREATE INDEX attribute_value_node ON attribute (value_node_id) WHERE value_node_id IS NOT NULL;
CREATE FUNCTION attribute_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.predicate IS DISTINCT FROM OLD.predicate THEN
        SELECT functional, value_type INTO NEW.functional, NEW.value_type FROM predicate WHERE name = NEW.predicate;
    END IF;
    IF TG_OP = 'INSERT' OR NEW.subject_id IS DISTINCT FROM OLD.subject_id THEN
        NEW.subject_label := (SELECT label FROM node WHERE id = NEW.subject_id);
    END IF;
    IF TG_OP = 'INSERT' OR NEW.value_node_id IS DISTINCT FROM OLD.value_node_id THEN
        NEW.value_node_label := (SELECT label FROM node WHERE id = NEW.value_node_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.subject_label, NEW.value_node_label);
    RETURN NEW;
END $$;
CREATE TRIGGER attribute_takes_parents_labels BEFORE INSERT OR UPDATE ON attribute FOR EACH ROW EXECUTE FUNCTION attribute_inherit();
CREATE TRIGGER attribute_never_falls BEFORE UPDATE ON attribute FOR EACH ROW EXECUTE FUNCTION label_never_falls();

CREATE TABLE attribute_evidence (
    attribute_id uuid NOT NULL REFERENCES attribute ON DELETE CASCADE,
    assertion_id uuid NOT NULL REFERENCES assertion ON DELETE RESTRICT,
    PRIMARY KEY (attribute_id, assertion_id)
);
CREATE INDEX attribute_evidence_assertion ON attribute_evidence (assertion_id);
CREATE TRIGGER attribute_evidence_raises AFTER INSERT ON attribute_evidence
    FOR EACH ROW EXECUTE FUNCTION evidence_raises('attribute', 'attribute_id', 'assertion', 'assertion_id');
CREATE TRIGGER assertion_raises_attributes AFTER UPDATE ON assertion FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('attribute_evidence', 'assertion_id', 'attribute_id', 'attribute');

-- A typed edge between two nodes, as extraction proposed it or the user made
-- it; the segments it was read from are its evidence.
CREATE TABLE relation (
    id          uuid PRIMARY KEY,
    src_id      uuid NOT NULL,
    src_label   label NOT NULL,
    dst_id      uuid NOT NULL,
    dst_label   label NOT NULL,
    type        relation_type NOT NULL,
    confidence  real CHECK (confidence BETWEEN 0 AND 1),
    status      relation_status NOT NULL DEFAULT 'proposed',
    provenance  jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(provenance) = 'object'),
    created_by  text NOT NULL CHECK (created_by <> ''),  -- 'user', or the extractor and its version
    label       label NOT NULL DEFAULT 'public',
    recorded_at timestamptz NOT NULL DEFAULT now(),
    expired_at  timestamptz,
    CONSTRAINT relation_key_with_label UNIQUE (id, label),
    FOREIGN KEY (src_id, src_label) REFERENCES node (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (dst_id, dst_label) REFERENCES node (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT relation_between_two CHECK (src_id <> dst_id),
    CONSTRAINT relation_label_floor CHECK (label >= src_label AND label >= dst_label)
);
CREATE UNIQUE INDEX relation_current ON relation (src_id, type, dst_id) WHERE expired_at IS NULL;
CREATE INDEX relation_src ON relation (src_id);
CREATE INDEX relation_dst ON relation (dst_id);
CREATE FUNCTION relation_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.src_id IS DISTINCT FROM OLD.src_id THEN
        NEW.src_label := (SELECT label FROM node WHERE id = NEW.src_id);
    END IF;
    IF TG_OP = 'INSERT' OR NEW.dst_id IS DISTINCT FROM OLD.dst_id THEN
        NEW.dst_label := (SELECT label FROM node WHERE id = NEW.dst_id);
    END IF;
    NEW.label := GREATEST(NEW.label, NEW.src_label, NEW.dst_label);
    RETURN NEW;
END $$;
CREATE TRIGGER relation_takes_parents_labels BEFORE INSERT OR UPDATE ON relation FOR EACH ROW EXECUTE FUNCTION relation_inherit();
CREATE TRIGGER relation_never_falls BEFORE UPDATE ON relation FOR EACH ROW EXECUTE FUNCTION label_never_falls();

CREATE TABLE relation_evidence (
    relation_id uuid NOT NULL REFERENCES relation ON DELETE CASCADE,
    segment_id  uuid NOT NULL REFERENCES segment ON DELETE CASCADE,
    PRIMARY KEY (relation_id, segment_id)
);
CREATE INDEX relation_evidence_segment ON relation_evidence (segment_id);
CREATE TRIGGER relation_evidence_raises AFTER INSERT ON relation_evidence
    FOR EACH ROW EXECUTE FUNCTION evidence_raises('relation', 'relation_id', 'segment', 'segment_id');
CREATE TRIGGER segment_raises_relations AFTER UPDATE ON segment FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('relation_evidence', 'segment_id', 'relation_id', 'relation');

-- ---- T3: the user model ----------------------------------------------------------------

-- What Alfred holds true of the user: a goal, a value, a habit, a state that
-- ends. Confidence is whether it is true; valid is when; salience is how much
-- it matters now, and only salience decays (§5.1). Archived, never deleted.
CREATE TABLE user_fact (
    id           uuid PRIMARY KEY,
    node_kind    node_kind NOT NULL DEFAULT 'user_fact' CHECK (node_kind = 'user_fact'),
    label        label NOT NULL,
    kind         fact_kind NOT NULL,
    statement    text NOT NULL CHECK (btrim(statement) <> '' AND statement IS NFC NORMALIZED),
    confidence   real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    valid        tstzrange NOT NULL CHECK (NOT isempty(valid)),
    review_at    timestamptz,
    salience     real NOT NULL DEFAULT 1 CHECK (salience >= 0),
    last_used_at timestamptz,
    status       fact_status NOT NULL DEFAULT 'active',
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    expired_at   timestamptz,
    CONSTRAINT user_fact_key_with_label UNIQUE (id, label),
    FOREIGN KEY (id, node_kind, label) REFERENCES node (id, kind, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT user_fact_is_personal CHECK (label >= 'personal')
);
CREATE INDEX user_fact_active ON user_fact (kind) WHERE status = 'active' AND expired_at IS NULL;
CREATE INDEX user_fact_review ON user_fact (review_at) WHERE review_at IS NOT NULL;
CREATE TRIGGER user_fact_makes_its_node BEFORE INSERT ON user_fact FOR EACH ROW EXECUTE FUNCTION facet_makes_its_node();
CREATE TRIGGER user_fact_takes_its_node AFTER DELETE ON user_fact FOR EACH ROW EXECUTE FUNCTION facet_takes_its_node();
CREATE TRIGGER user_fact_label_is_its_nodes BEFORE UPDATE ON user_fact
    FOR EACH ROW WHEN (NEW.label IS DISTINCT FROM OLD.label) EXECUTE FUNCTION facet_label_is_its_nodes();

-- A user fact's evidence: the assertions (the user's own, with their quotes)
-- it was learned from. Its label lives on its node, so that is what rises.
CREATE TABLE user_fact_evidence (
    user_fact_id uuid NOT NULL REFERENCES user_fact ON DELETE CASCADE,
    assertion_id uuid NOT NULL REFERENCES assertion ON DELETE RESTRICT,
    PRIMARY KEY (user_fact_id, assertion_id)
);
CREATE INDEX user_fact_evidence_assertion ON user_fact_evidence (assertion_id);
CREATE TRIGGER user_fact_evidence_raises AFTER INSERT ON user_fact_evidence
    FOR EACH ROW EXECUTE FUNCTION evidence_raises('node', 'user_fact_id', 'assertion', 'assertion_id');
CREATE TRIGGER assertion_raises_user_facts AFTER UPDATE ON assertion FOR EACH ROW WHEN (NEW.label > OLD.label)
    EXECUTE FUNCTION evidence_rises('user_fact_evidence', 'assertion_id', 'user_fact_id', 'node');

-- A decision the user made, to be reviewed against what came of it.
CREATE TABLE decision (
    id               uuid PRIMARY KEY,
    node_kind        node_kind NOT NULL DEFAULT 'decision' CHECK (node_kind = 'decision'),
    label            label NOT NULL,
    title            text NOT NULL CHECK (btrim(title) <> ''),
    context          text NOT NULL DEFAULT '',
    options          jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(options) = 'array'),
    choice           text,
    rationale        text,
    expected_outcome text,
    decided_at       timestamptz,
    review_at        timestamptz,
    outcome          text,
    lessons          text,
    recorded_at      timestamptz NOT NULL DEFAULT now(),
    expired_at       timestamptz,
    FOREIGN KEY (id, node_kind, label) REFERENCES node (id, kind, label) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT decision_is_personal CHECK (label >= 'personal')
);
CREATE INDEX decision_review ON decision (review_at) WHERE review_at IS NOT NULL;
CREATE TRIGGER decision_makes_its_node BEFORE INSERT ON decision FOR EACH ROW EXECUTE FUNCTION facet_makes_its_node();
CREATE TRIGGER decision_takes_its_node AFTER DELETE ON decision FOR EACH ROW EXECUTE FUNCTION facet_takes_its_node();
CREATE TRIGGER decision_label_is_its_nodes BEFORE UPDATE ON decision
    FOR EACH ROW WHEN (NEW.label IS DISTINCT FROM OLD.label) EXECUTE FUNCTION facet_label_is_its_nodes();

-- ---- embeddings ------------------------------------------------------------------------

-- One table per kind of thing embedded, so that each embedding is its
-- parent's by a foreign key: its label is the parent's, and goes with it.
-- vec has no fixed dimension, so models of any size share the column; each
-- model's (model_id, dims) key and the CHECK hold every vector to its model's.
CREATE TABLE segment_embedding (
    segment_id uuid NOT NULL,
    model_id   smallint NOT NULL,
    dims       smallint NOT NULL,
    label      label NOT NULL,  -- the segment's
    vec        halfvec NOT NULL,
    PRIMARY KEY (segment_id, model_id),
    FOREIGN KEY (segment_id, label) REFERENCES segment (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (model_id, dims) REFERENCES embedding_model (id, dims) ON DELETE RESTRICT,
    CONSTRAINT segment_embedding_dims CHECK (vector_dims(vec) = dims)
);
CREATE FUNCTION segment_embedding_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.label := (SELECT label FROM segment WHERE id = NEW.segment_id);
    NEW.dims := (SELECT dims FROM embedding_model WHERE id = NEW.model_id);
    RETURN NEW;
END $$;
CREATE TRIGGER segment_embedding_takes_parents_labels BEFORE INSERT ON segment_embedding
    FOR EACH ROW EXECUTE FUNCTION segment_embedding_inherit();

CREATE TABLE proposition_embedding (
    proposition_id uuid NOT NULL,
    model_id       smallint NOT NULL,
    dims           smallint NOT NULL,
    label          label NOT NULL,  -- the proposition's
    vec            halfvec NOT NULL,
    PRIMARY KEY (proposition_id, model_id),
    FOREIGN KEY (proposition_id, label) REFERENCES proposition (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (model_id, dims) REFERENCES embedding_model (id, dims) ON DELETE RESTRICT,
    CONSTRAINT proposition_embedding_dims CHECK (vector_dims(vec) = dims)
);
CREATE FUNCTION proposition_embedding_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.label := (SELECT label FROM proposition WHERE id = NEW.proposition_id);
    NEW.dims := (SELECT dims FROM embedding_model WHERE id = NEW.model_id);
    RETURN NEW;
END $$;
CREATE TRIGGER proposition_embedding_takes_parents_labels BEFORE INSERT ON proposition_embedding
    FOR EACH ROW EXECUTE FUNCTION proposition_embedding_inherit();

CREATE TABLE entity_embedding (
    entity_id uuid NOT NULL,
    model_id  smallint NOT NULL,
    dims      smallint NOT NULL,
    label     label NOT NULL,  -- the entity's
    vec       halfvec NOT NULL,
    PRIMARY KEY (entity_id, model_id),
    FOREIGN KEY (entity_id, label) REFERENCES entity (id, label) ON UPDATE CASCADE ON DELETE CASCADE,
    FOREIGN KEY (model_id, dims) REFERENCES embedding_model (id, dims) ON DELETE RESTRICT,
    CONSTRAINT entity_embedding_dims CHECK (vector_dims(vec) = dims)
);
CREATE FUNCTION entity_embedding_inherit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.label := (SELECT label FROM entity WHERE id = NEW.entity_id);
    NEW.dims := (SELECT dims FROM embedding_model WHERE id = NEW.model_id);
    RETURN NEW;
END $$;
CREATE TRIGGER entity_embedding_takes_parents_labels BEFORE INSERT ON entity_embedding
    FOR EACH ROW EXECUTE FUNCTION entity_embedding_inherit();

-- ---- the ops log ---------------------------------------------------------------------------

-- Every correction made to what extraction produced (a merge, a split, a
-- rejected relation, a confirmed fact, a label), aimed at content (its hash
-- and a quote selector) rather than at row ids, so that it is replayed after
-- every re-extraction. Append-only; the user's acts, so personal.
CREATE TABLE ops_log (
    id           uuid PRIMARY KEY,
    op           operation NOT NULL,
    target_hash  text NOT NULL CHECK (target_hash ~ '^[0-9a-f]{64}$'),
    target_quote jsonb NOT NULL CHECK (jsonb_typeof(target_quote) = 'object'),
    payload      jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(payload) = 'object'),
    actor        text NOT NULL CHECK (actor <> ''),  -- 'user', or the component and its version
    label        label NOT NULL DEFAULT 'personal',
    recorded_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ops_log_is_personal CHECK (label >= 'personal')
);
CREATE INDEX ops_log_recorded_at ON ops_log (recorded_at);
CREATE TRIGGER ops_log_append_only BEFORE UPDATE OR DELETE ON ops_log FOR EACH ROW EXECUTE FUNCTION append_only();
CREATE TRIGGER ops_log_append_only_whole BEFORE TRUNCATE ON ops_log FOR EACH STATEMENT EXECUTE FUNCTION append_only();
