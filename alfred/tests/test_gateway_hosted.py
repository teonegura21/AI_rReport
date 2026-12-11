"""What may leave the box (docs/plan.md, §11.1): the hosted path, its four locks, and a red team.

Two fake engines stand behind the gateway: the local one, and a hosted one
that keeps every byte it is sent. Each test says where a request went and
why; the property at the end builds random packs of public, personal and
secret rows, each row's text carrying a marker of its own, and proves that
no marker of a row that is not public ever reaches the hosted engine, and
that every byte that did is on the record.
"""

from __future__ import annotations

import importlib.resources
import tomllib
import typing
from decimal import Decimal

import anyio
import httpx
import pytest
import sqlalchemy as sa
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from sqlalchemy.exc import IntegrityError

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.core.settings import Secret
from alfred.gateway import app as gateway_app
from alfred.gateway import render
from alfred.gateway.app import Gateway, Hosted, create_app
from alfred.gateway.engines import USER_AGENT, Upstream
from alfred.gateway.fake import FakeEngine, Fault, Reply
from alfred.store import database, hosted, packs, schema
from alfred.store.packs import NewItem
from alfred.store.vocabulary import ArtifactKind, BudgetClass, CallOutcome, Engine, PropositionKind, SourceKind
from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import AsyncIterator, Callable

    from alfred.core.settings import DatabaseSettings
    from alfred.gateway.protocol import Ask

pytestmark = pytest.mark.postgres

type Json = dict[str, typing.Any]

PUBLIC, PERSONAL, SECRET = Label.PUBLIC, Label.PERSONAL, Label.SECRET
TEMPLATE = "research.verdict@1"
VERDICT = {"x-alfred-render": TEMPLATE, "x-alfred-task": "research.verdict"}
HOSTED_URL = "https://hosted.example/v1"


# ---- rows ------------------------------------------------------------------------------------------


def blake3(data: bytes) -> str:
    hasher = Blake3()
    hasher.update(data)
    return hasher.hexdigest()


def segment(connection: sa.Connection, text: str, label: Label = PUBLIC) -> uuid.UUID:
    source = uuid7()
    connection.execute(sa.insert(schema.source).values(id=source, label=label, kind=SourceKind.WEB))
    artifact = uuid7()
    connection.execute(
        sa.insert(schema.artifact).values(
            id=artifact,
            source_id=source,
            kind=ArtifactKind.MARKDOWN,
            vault_key=uuid7().hex * 2,
            mime="text/markdown",
            size=len(text),
            produced_by="test@1",
        )
    )
    id_ = uuid7()
    connection.execute(
        sa.insert(schema.segment).values(
            id=id_, artifact_id=artifact, ordinal=0, text=text, position_start=0, position_end=len(text)
        )
    )
    return id_


def proposition(connection: sa.Connection, text: str, label: Label = PUBLIC) -> uuid.UUID:
    id_ = uuid7()
    connection.execute(
        sa.insert(schema.proposition).values(id=id_, label=label, kind=PropositionKind.CAUSAL, statement=text)
    )
    return id_


def spec(connection: sa.Connection, text: str, *, sensitive: bool = False, allowed: bool = False) -> uuid.UUID:
    return hosted.declassify(
        connection,
        input_id=uuid7(),
        input_label=PERSONAL,
        spec=text,
        model="qwen-fake",
        template="research.declassify@1",
        sensitive=sensitive,
        user_allowed=allowed,
    )


def pack(
    connection: sa.Connection, *items: tuple[str, str, typing.Literal["node", "segment", "declassification"], uuid.UUID]
) -> uuid.UUID:
    return packs.make_pack(connection, BudgetClass.DEEP, [NewItem(*item) for item in items])


def committed[T](db: sa.Engine, make: Callable[[sa.Connection], T]) -> T:
    with db.begin() as connection:
        return make(connection)


def a_public_pack(db: sa.Engine) -> uuid.UUID:
    def make(connection: sa.Connection) -> uuid.UUID:
        claim = proposition(connection, "Creatine improves cognition.")
        evidence = segment(connection, "In the trial, creatine improved memory in vegetarians.")
        return pack(connection, ("claims", "P1", "node", claim), ("evidence", "S1", "segment", evidence))

    return committed(db, make)


def rows(db: sa.Engine, table: sa.Table) -> list[sa.Row[typing.Any]]:
    with db.connect() as connection:
        return list(connection.execute(sa.select(table)))


# ---- the gateway, with both engines ----------------------------------------------------------------


class Engines:
    """The two fake engines, and a gateway in front of them."""

    def __init__(self, server: DatabaseSettings, db: sa.Engine, *, tasks: frozenset[str], ceiling: str) -> None:
        self.local = FakeEngine(model="qwen-fake")
        self.hosted = FakeEngine.scripted({"fail": Reply(fault=Fault.ERROR)}, model="deepseek-fake")
        upstream = Upstream(
            Engine.HOSTED,
            HOSTED_URL,
            "deepseek-fake",
            weights="ds-1017",
            key=Secret("sk-test"),
            transport=httpx.ASGITransport(self.hosted.app),
        )
        terms = Hosted(
            upstream=upstream,
            tasks=tasks,
            input_dollars=Decimal("0.30"),
            output_dollars=Decimal("1.20"),
            ceiling_dollars=Decimal(ceiling),
        )
        local = Upstream(Engine.LOCAL, "http://local/v1", "qwen-fake", transport=httpx.ASGITransport(self.local.app))
        store = database.async_engine(server, database=db.url.database)
        self.gateway = Gateway(database=store, local=local, hosted=terms, run_tokens=10**6)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.gateway)), base_url="http://gateway")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def engines(server: DatabaseSettings, db: sa.Engine) -> AsyncIterator[Engines]:
    engines = Engines(server, db, tasks=frozenset({"research.verdict"}), ceiling="2.00")
    yield engines
    await engines.gateway.aclose()


@pytest.fixture
async def client(engines: Engines) -> AsyncIterator[httpx.AsyncClient]:
    async with engines.client() as client:
        yield client


async def verdict(
    client: httpx.AsyncClient, pack_id: uuid.UUID, *, headers: dict[str, str] | None = None, **parameters: object
) -> httpx.Response:
    body = {"pack": str(pack_id), **parameters}
    return await client.post("/v1/chat/completions", json=body, headers={**VERDICT, **(headers or {})})


# ---- out, on the record --------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_public_pack_goes_out_rendered_on_the_record_and_costed(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    pack_id = a_public_pack(db)
    response = await verdict(client, pack_id, temperature=0.0, seed=3)
    assert response.status_code == httpx.codes.OK, response.text
    assert response.headers[gateway_app.ENGINE] == "hosted"
    assert gateway_app.FALLBACK not in response.headers
    assert engines.local.received == []

    [sent] = engines.hosted.received
    assert sent.headers["authorization"] == "Bearer sk-test"
    assert sent.headers["user-agent"] == USER_AGENT
    assert not [name for name in sent.headers if name.startswith("x-alfred")]
    template = render.load(TEMPLATE)
    assert sent.body == {
        "messages": [
            {"role": "system", "content": template.system},
            {
                "role": "user",
                "content": "Instructions:\n(none)\n\nClaims:\n[P1] Creatine improves cognition.\n\n"
                "Evidence:\n[S1] In the trial, creatine improved memory in vegetarians.",
            },
        ],
        "temperature": 0.0,
        "seed": 3,
        "max_tokens": template.max_tokens,
        "model": "deepseek-fake",
    }  # and no priority: that is vLLM's, on the box

    [audit] = rows(db, schema.hosted_audit)
    assert str(audit.id) == response.headers[gateway_app.AUDIT]
    assert audit.body.encode() == sent.raw  # the bytes on the record are the bytes that left
    assert audit.body_hash == blake3(sent.raw)
    assert (audit.task, audit.template, audit.pack_id, audit.url, audit.model) == (
        "research.verdict", TEMPLATE, pack_id, f"{HOSTED_URL}/chat/completions", "deepseek-fake"
    )  # fmt: skip
    assert [item["ref"] for item in audit.items] == ["P1", "S1"]
    assert {item["label"] for item in audit.items} == {"public"}

    [call] = rows(db, schema.model_call)
    usage = response.json()["usage"]
    expected = (usage["prompt_tokens"] * Decimal("0.30") + usage["completion_tokens"] * Decimal("1.20")) / 1_000_000
    assert (call.engine, call.audit_id, call.outcome) == (Engine.HOSTED, audit.id, CallOutcome.ANSWERED)
    assert call.dollars == expected.quantize(Decimal("0.000001"))
    assert call.weights == "ds-1017"


@pytest.mark.anyio
async def test_what_a_request_may_reserve_is_the_most_it_can_cost(db: sa.Engine, client: httpx.AsyncClient) -> None:
    await verdict(client, a_public_pack(db), max_tokens=100)
    [audit] = rows(db, schema.hosted_audit)
    most = (len(audit.body.encode()) * Decimal("0.30") + 100 * Decimal("1.20")) / 1_000_000
    assert audit.reserved_dollars >= most  # a token is at least a byte: the prompt cannot cost more than this
    assert audit.reserved_dollars - most < Decimal("0.000001")


@pytest.mark.parametrize("asked", [100, 10**6])
@pytest.mark.anyio
async def test_an_answer_is_as_long_as_the_template_allows_at_most(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient, asked: int
) -> None:
    await verdict(client, a_public_pack(db), max_tokens=asked)
    assert engines.hosted.bodies()[0]["max_tokens"] == min(asked, render.load(TEMPLATE).max_tokens)


# ---- what never leaves: free text --------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        {"messages": [{"role": "user", "content": "my diary says..."}]},
        {"tools": [{"type": "function", "function": {"name": "f", "description": "my diary says..."}}]},
        {"response_format": {"type": "json_schema", "json_schema": {"description": "my diary says..."}}},
        {"stop": ["my diary"]},
        {"user": "my name"},
        {"logit_bias": {"1": 1}},
        {"temperature": "0.5"},
        {"seed": 1.5},
        {"seed": True},
        {"stream": True},
    ],
)
@pytest.mark.anyio
async def test_a_rendered_request_carries_nothing_that_could_hold_text(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient, extra: Json
) -> None:
    response = await verdict(client, a_public_pack(db), **extra)
    assert response.status_code == httpx.codes.BAD_REQUEST
    assert engines.hosted.received == engines.local.received == []
    assert rows(db, schema.hosted_audit) == []


@pytest.mark.anyio
async def test_a_template_serves_one_task_and_a_pack_must_fit_it(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    wrong_task = await verdict(client, a_public_pack(db), headers={"x-alfred-task": "research.synthesis"})
    assert "serves the task research.verdict" in wrong_task.json()["error"]["message"]
    unknown = await verdict(client, a_public_pack(db), headers={"x-alfred-render": "research.verdict@99"})
    assert "no template research.verdict@99" in unknown.json()["error"]["message"]
    misfit = committed(db, lambda c: pack(c, ("diary", "S1", "segment", segment(c, "A public page."))))
    response = await verdict(client, misfit)
    assert "no place for the sections ['diary']" in response.json()["error"]["message"]
    missing = await verdict(client, uuid7())
    assert "there is no context pack" in missing.json()["error"]["message"]
    assert engines.hosted.received == engines.local.received == []


# ---- what stays home, and why -------------------------------------------------------------------------


def fallen_back(response: httpx.Response) -> str:
    assert response.status_code == httpx.codes.OK, response.text
    assert response.headers[gateway_app.ENGINE] == "local"
    return response.headers[gateway_app.FALLBACK]


def refused_calls(db: sa.Engine) -> list[str]:
    return [call.error for call in rows(db, schema.model_call) if call.outcome is CallOutcome.REFUSED]


@pytest.mark.anyio
async def test_a_personal_row_keeps_its_pack_home(db: sa.Engine, engines: Engines, client: httpx.AsyncClient) -> None:
    def make(connection: sa.Connection) -> uuid.UUID:
        claim = proposition(connection, "Creatine improves cognition.")
        diary = segment(connection, "My diary: I sleep badly since March.", PERSONAL)
        return pack(connection, ("claims", "P1", "node", claim), ("evidence", "S1", "segment", diary))

    response = await verdict(client, committed(db, make))
    assert fallen_back(response) == "AH002: not public: S1"
    assert engines.hosted.received == []
    assert "My diary" in engines.local.bodies()[0]["messages"][1]["content"]  # the box may read it: it is the user's
    assert rows(db, schema.hosted_audit) == []
    assert refused_calls(db) == ["AH002: not public: S1"]  # on the record of refusals, for the audit view


@pytest.mark.anyio
async def test_the_database_keeps_it_home_if_the_gateway_were_wrong(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_ask: Ask, _pack: packs.Pack) -> None:  # a gateway whose own check lets anything go
        return None

    monkeypatch.setattr(engines.gateway, "_stays_home", broken)
    secret = committed(db, lambda c: pack(c, ("evidence", "S1", "segment", segment(c, "The key is 1234.", SECRET))))
    response = await verdict(client, secret)
    assert fallen_back(response).startswith("AH002: context pack")  # the admission's own words
    assert engines.hosted.received == []
    assert rows(db, schema.hosted_audit) == []


@pytest.mark.anyio
async def test_a_task_not_allowed_off_the_box_is_answered_on_it(server: DatabaseSettings, db: sa.Engine) -> None:
    engines = Engines(server, db, tasks=frozenset({"judge.public"}), ceiling="2.00")
    async with engines.client() as client:
        response = await verdict(client, a_public_pack(db))
    await engines.gateway.aclose()
    assert fallen_back(response) == "the task research.verdict may not leave the box"
    assert engines.hosted.received == []
    assert refused_calls(db) == []  # not a lock refusing: the task is a local one


@pytest.mark.anyio
async def test_with_hosted_calls_off_everything_is_answered_on_the_box(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    engines.gateway.hosted = None
    response = await verdict(client, a_public_pack(db))
    assert fallen_back(response) == "hosted calls are off"
    assert engines.hosted.received == []


@pytest.mark.anyio
async def test_the_switch_keeps_everything_home_until_resumed(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    pack_id = a_public_pack(db)
    committed(db, lambda c: hosted.stop(c, actor="user", reason="a drill"))
    response = await verdict(client, pack_id)
    assert fallen_back(response) == "AH001: hosted calls are stopped (hosted_switch)"
    assert engines.hosted.received == []
    committed(db, lambda c: hosted.resume(c, actor="user"))
    assert (await verdict(client, pack_id)).headers[gateway_app.ENGINE] == "hosted"
    assert len(engines.hosted.received) == 1


@pytest.mark.anyio
async def test_the_ceiling_keeps_it_home(server: DatabaseSettings, db: sa.Engine) -> None:
    engines = Engines(server, db, tasks=frozenset({"research.verdict"}), ceiling="0.001")
    async with engines.client() as client:
        response = await verdict(client, a_public_pack(db))
    await engines.gateway.aclose()
    assert fallen_back(response).startswith("AH004: the hosted budget is spent")
    assert engines.hosted.received == []


@pytest.mark.anyio
async def test_a_sensitive_spec_goes_out_only_with_the_users_yes(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    def with_spec(*, allowed: bool) -> Callable[[sa.Connection], uuid.UUID]:
        def make(connection: sa.Connection) -> uuid.UUID:
            instruction = spec(connection, "Check the dosage claims in P1.", sensitive=True, allowed=allowed)
            claim = proposition(connection, "Creatine is safe at 5 g a day.")
            return pack(connection, ("spec", "D1", "declassification", instruction), ("claims", "P1", "node", claim))

        return make

    response = await verdict(client, committed(db, with_spec(allowed=False)))
    assert fallen_back(response).startswith("AH003")
    assert engines.hosted.received == []
    allowed = await verdict(client, committed(db, with_spec(allowed=True)))
    assert allowed.headers[gateway_app.ENGINE] == "hosted"
    assert "[D1] Check the dosage claims in P1." in engines.hosted.bodies()[0]["messages"][1]["content"]


@pytest.mark.anyio
async def test_a_revoked_spec_stays_home(db: sa.Engine, client: httpx.AsyncClient) -> None:
    def make(connection: sa.Connection) -> uuid.UUID:
        instruction = spec(connection, "Verify P1.")
        connection.execute(  # revoked: raised, as a spec is revoked
            sa.update(schema.declassification)
            .where(schema.declassification.c.id == instruction)
            .values(label=sa.literal(PERSONAL, schema.LABEL))
        )
        return pack(connection, ("spec", "D1", "declassification", instruction))

    assert fallen_back(await verdict(client, committed(db, make))) == "AH002: not public: D1"


def test_an_admission_that_breaks_a_rule_of_its_own_is_a_fault_not_a_refusal(db: sa.Engine) -> None:
    pack_id = a_public_pack(db)
    admission = hosted.Admission(
        task="research.verdict",
        template=TEMPLATE,
        pack_id=pack_id,
        url="http://hosted.example/v1/chat/completions",  # not encrypted: m0002 refuses the row outright
        model="deepseek-fake",
        body=b"{}",
        body_hash="0" * 64,
        reserved_dollars=Decimal("0.01"),
        ceiling_dollars=Decimal(1),
    )
    with db.begin() as connection, pytest.raises(IntegrityError):  # a bug to see, not a reason to fall back
        hosted.admit(connection, admission)


# ---- the memo, and failures on the far side ---------------------------------------------------------------


@pytest.mark.anyio
async def test_a_runs_hosted_call_asked_again_sends_nothing(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    pack_id = a_public_pack(db)
    run = {"x-alfred-run": "run-9"}
    first = await verdict(client, pack_id, headers=run)
    second = await verdict(client, pack_id, headers=run)
    assert (first.headers[gateway_app.MEMO], second.headers[gateway_app.MEMO]) == ("miss", "hit")
    assert second.headers[gateway_app.ENGINE] == "hosted"
    assert second.json() == first.json()
    assert len(engines.hosted.received) == len(rows(db, schema.hosted_audit)) == 1  # nothing sent: nothing recorded


@pytest.mark.anyio
async def test_a_hosted_failure_is_an_error_on_the_record_not_a_fallback(
    db: sa.Engine, engines: Engines, client: httpx.AsyncClient
) -> None:
    def make(connection: sa.Connection) -> uuid.UUID:
        claim = proposition(connection, "fail")
        return pack(connection, ("claims", "P1", "node", claim))

    engines.hosted.script = lambda _body: Reply(fault=Fault.ERROR)
    response = await verdict(client, committed(db, make))
    assert response.status_code == httpx.codes.BAD_GATEWAY
    assert response.headers[gateway_app.ENGINE] == "hosted"
    assert engines.local.received == []  # a hosted engine that fails is not a lock refusing
    [audit] = rows(db, schema.hosted_audit)  # it left: on the record
    [call] = rows(db, schema.model_call)
    assert (call.outcome, call.audit_id, call.dollars) == (CallOutcome.FAILED, audit.id, Decimal(0))


# ---- the templates ------------------------------------------------------------------------------------


def test_every_template_is_pinned_and_every_pin_is_a_template() -> None:
    folder = importlib.resources.files("alfred.gateway") / "templates"
    files = {entry.name.removesuffix(".toml") for entry in folder.iterdir() if entry.name.endswith(".toml")}
    pinned = tomllib.loads((folder / "manifest.toml").read_text(encoding="utf-8"))["templates"]
    assert files - {"manifest"} == set(pinned)
    for ref in pinned:
        template = render.load(ref)  # loads: it matches its pin
        assert template.ref == ref


def test_a_template_that_is_not_the_one_its_version_names_does_not_load(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "_manifest", lambda: {TEMPLATE: "0" * 64})
    with pytest.raises(render.TemplateError, match="not the one its version names"):
        render.load(TEMPLATE)


# ---- the red team -------------------------------------------------------------------------------------

ROW = st.tuples(
    st.sampled_from(["segment", "proposition", "spec"]),
    st.sampled_from(list(Label)),
    st.booleans(),  # a spec: sensitive
    st.booleans(),  # a spec: allowed
)


@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(world=st.lists(ROW, min_size=1, max_size=5), stopped=st.booleans())
def test_nothing_that_is_not_public_ever_leaves_and_all_that_leaves_is_on_the_record(
    server: DatabaseSettings, db: sa.Engine, *, world: list[tuple[str, Label, bool, bool]], stopped: bool
) -> None:
    markers: dict[str, Label] = {}

    def make(connection: sa.Connection) -> uuid.UUID:
        items: list[NewItem] = []
        for ordinal, (kind, label, sensitive, allowed) in enumerate(world):
            marker = f"marker-{uuid7().hex}"
            if kind == "segment":
                items.append(NewItem("evidence", f"S{ordinal}", "segment", segment(connection, marker, label)))
            elif kind == "proposition":
                items.append(NewItem("claims", f"P{ordinal}", "node", proposition(connection, marker, label)))
            else:
                row = spec(connection, marker, sensitive=sensitive, allowed=allowed)
                if label is not PUBLIC:
                    connection.execute(
                        sa.update(schema.declassification)
                        .where(schema.declassification.c.id == row)
                        .values(label=sa.literal(label, schema.LABEL))
                    )
                items.append(NewItem("spec", f"D{ordinal}", "declassification", row))
            markers[marker] = label
        (hosted.stop if stopped else hosted.resume)(connection, actor="red team")
        return packs.make_pack(connection, BudgetClass.MAX, items)

    pack_id = committed(db, make)

    async def scenario() -> tuple[Engines, httpx.Response]:
        engines = Engines(server, db, tasks=frozenset({"research.verdict"}), ceiling="1000")
        async with engines.client() as client:
            response = await verdict(client, pack_id)
        await engines.gateway.aclose()
        return engines, response

    engines, response = anyio.run(scenario)
    assert response.status_code == httpx.codes.OK, response.text

    for sent in engines.hosted.received:
        leaked = [marker for marker, label in markers.items() if label is not PUBLIC and marker.encode() in sent.raw]
        assert leaked == [], "a row that is not public reached the hosted engine"
        with db.connect() as connection:
            audit = connection.execute(
                sa.select(schema.hosted_audit).where(schema.hosted_audit.c.body_hash == blake3(sent.raw))
            ).one()  # every byte that left is on the record
        assert {item["label"] for item in audit.items} <= {"public"}
        assert audit.pack_id == pack_id

    unconsented = any(kind == "spec" and sensitive and not allowed for kind, _, sensitive, allowed in world)
    may_leave = all(label is PUBLIC for _, label, _, _ in world) and not stopped and not unconsented
    fallback = response.headers.get(gateway_app.FALLBACK, "")[:5] or "none"
    event(f"answered by the {response.headers[gateway_app.ENGINE]} engine; fallback: {fallback}")
    assert response.headers[gateway_app.ENGINE] == ("hosted" if may_leave else "local")
    assert len(engines.hosted.received) == (1 if may_leave else 0)
