"""Overseer > Deployments > DNS: the records on the project's domain, read
and changed through its registrar (``app.services.ops.dns``), as the
``dns`` CLI does; every change audited."""

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import overseer_deploy_actions as actions
from app.core import exposure
from app.core.config import settings
from app.services.ops import dns
from app.services.ops.types import CreatedRecord, DnsRecord, RetrievedRecord
from app.services.system import hosting
from tests._audit import recording
from tests._secret_settings import FakeStore, use_store
from tests.web.dom import chosen, location, one, select, table_rows, text, triggers
from tests.web.overseer import page_html, sign_in, status_with

PAGE = f"{actions.PAGE}/dns"
RECORDS = f"{actions.PARTIALS}/dns/records"
SERVER = "203.0.113.7"
KEYS = {name: f"{name.lower()}-test" for name in dns.PROVIDER.keys}


class FakeRegistrar:
    """The registrar, keeping its records in a list."""

    name = "porkbun"

    def __init__(self, *records: RetrievedRecord) -> None:
        self.records = list(records)

    async def list_dns_records(self, domain: str) -> list[RetrievedRecord]:
        return list(self.records)

    async def create_dns_records(
        self, domain: str, records: list[DnsRecord]
    ) -> list[CreatedRecord]:
        made = []
        for r in records:
            found = RetrievedRecord(
                provider_id=str(100 + len(self.records)),
                host=r.host,
                type=r.type,
                value=r.value,
                ttl=r.ttl,
                priority=r.priority,
            )
            self.records.append(found)
            made.append(CreatedRecord(r, found.provider_id, datetime.now(UTC)))
        return made

    async def edit_dns_record(
        self, domain: str, provider_id: str, record: DnsRecord
    ) -> None:
        self.records = [
            RetrievedRecord(
                provider_id,
                record.host,
                record.type,
                record.value,
                record.ttl,
                record.priority,
            )
            if r.provider_id == provider_id
            else r
            for r in self.records
        ]

    async def delete_dns_record(self, domain: str, provider_id: str) -> None:
        self.records = [r for r in self.records if r.provider_id != provider_id]


APEX = RetrievedRecord(provider_id="1", host="", type="A", value=SERVER, ttl=600)
WWW = RetrievedRecord(provider_id="2", host="www", type="A", value=SERVER, ttl=600)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    """No Porkbun keys in ``.env``; a secrets store holding them."""
    for name in KEYS:
        monkeypatch.setitem(settings.__dict__, name, None)
    found = use_store(monkeypatch)
    found.values.update(KEYS)
    return found


@pytest.fixture
def registrar(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, store: FakeStore
) -> FakeRegistrar:
    """The dev build, on example.com, deploying to ``SERVER``."""
    sign_in(app, monkeypatch, status_with())
    monkeypatch.setattr(settings, "BUILD_ID", exposure.LOCAL)
    monkeypatch.setattr(settings, "BASE_DOMAIN", "Example.com")
    server = {"server": {"host": SERVER, "user": "root", "path": "/opt/app"}}
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: server)
    fake = FakeRegistrar(APEX, WWW)
    monkeypatch.setattr(dns, "registrar", lambda: fake)
    return fake


@pytest.fixture
def client(registrar: FakeRegistrar, app: FastAPI) -> TestClient:
    return TestClient(app)


def _form(html: str) -> dict[str, str | None]:
    """What the record form holds, by field."""
    fields = {i.get("name"): i.get("value") for i in select(html, "form input[name]")}
    return fields | {"type": chosen(html, "select[name=type]")}


def _rows(client: TestClient) -> list[dict[str, Any]]:
    return table_rows(page_html(client, PAGE), "#deployments-dns table")


def test_dns_is_a_deployments_section(
    client: TestClient,
) -> None:
    html = page_html(client, actions.PAGE)
    assert text(one(html, f'a[href="{PAGE}"]')) == "DNS"


def test_lists_the_domains_records(
    client: TestClient,
) -> None:
    rows = _rows(client)
    assert [
        {k: text(v) for k, v in row.items() if k in ("Type", "Host", "Value", "TTL")}
        for row in rows
    ] == [
        {"Type": "A", "Host": "@", "Value": SERVER, "TTL": "600"},
        {"Type": "A", "Host": "www", "Value": SERVER, "TTL": "600"},
    ]


def test_a_deployed_server_manages_its_records_too(
    client: TestClient, registrar: FakeRegistrar, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The records live at the registrar, not with the deploy agent, so a
    deployed build reads and changes them as the dev build does."""
    monkeypatch.setattr(settings, "BUILD_ID", "deployed-build")
    html = page_html(client, PAGE)
    hosts = [text(row["Host"]) for row in table_rows(html, "#deployments-dns table")]
    assert hosts == ["@", "www"]
    add = one(html, f'#overseer-main header [hx-get="{RECORDS}/new"]')
    assert text(add) == "Add record"


def test_the_card_names_where_the_records_live(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    """Its registrar, by logo and name, as Settings shows a provider."""
    header = one(page_html(client, PAGE), "#deployments-dns header")
    assert one(header, "img").get("src") == dns.PROVIDER.logo
    assert text(header) == "example.com Porkbun"


def test_a_rows_changes_wait_behind_its_menu(
    client: TestClient,
) -> None:
    """Edit and Delete are a row's rarer actions: behind its "...", not a
    button on every row."""
    actions_cell = _rows(client)[1]["Actions"]
    menu = one(actions_cell, "details[data-dropdown]")
    items = {text(b): b.get("hx-get") for b in select(menu, "[role=menu] button")}
    assert items == {
        "Edit": f"{RECORDS}/2/edit",
        "Delete": f"{RECORDS}/2/confirm-delete",
    }


MAIL = RetrievedRecord(
    provider_id="3", host="", type="MX", value="mx.example.net", ttl=3600, priority=10
)
CAA = RetrievedRecord("4", "", "CAA", '0 issue "letsencrypt.org"', 600)


def test_a_new_records_form_offers_the_server_and_the_registrars_floor(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    """Empty but for the lowest TTL it takes; an A record's IP is the
    server's unless typed."""
    new = client.get(f"{RECORDS}/new").text
    assert one(new, "form").get("hx-post") == RECORDS
    assert one(new, "input[name=value]").get("placeholder") == SERVER
    ttl = one(new, "input[name=ttl]")
    assert (ttl.get("value"), ttl.get("min")) == ("600", "600")
    client.post(RECORDS, data={"host": "api", "type": "A", "ttl": "", "priority": ""})
    assert (registrar.records[-1].ttl, registrar.records[-1].priority) == (600, None)


@pytest.mark.parametrize(
    ("record", "held"),
    [
        (WWW, {"host": "www", "type": "A", "value": SERVER}),
        (MAIL, {"type": "MX", "ttl": "3600", "priority": "10"}),
        (CAA, {"type": "CAA"}),  # a type the form does not offer is kept
    ],
    ids=lambda given: getattr(given, "type", ""),
)
def test_an_edit_is_the_same_form_holding_what_the_record_has(
    client: TestClient,
    registrar: FakeRegistrar,
    record: RetrievedRecord,
    held: dict[str, str],
) -> None:
    """So an edit never turns an MX record into an A record, or its TTL
    into the default."""
    registrar.records = [APEX, record]
    edit = client.get(f"{RECORDS}/{record.provider_id}/edit").text
    assert one(edit, "form").get("hx-post") == f"{RECORDS}/{record.provider_id}"
    assert held.items() <= _form(edit).items()


def test_an_a_record_points_at_the_server_unless_told(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    audit = recording(client)
    response = client.post(RECORDS, data={"host": "Overseer", "type": "A"})
    assert location(response) == PAGE
    assert triggers(response)["toast"]["text"] == (
        f"Added A overseer.example.com → {SERVER}"
    )
    added = registrar.records[-1]
    assert (added.host, added.type, added.value) == ("overseer", "A", SERVER)
    (event,) = audit.events
    assert (event["event_type"], event["outcome"]) == ("deploy.dns_set", "requested")
    client.post(RECORDS, data={"host": "cdn", "type": "cname", "value": "x.net"})
    assert (registrar.records[-1].type, registrar.records[-1].value) == (
        "CNAME",
        "x.net",
    )


def test_a_deployed_server_points_an_a_record_at_itself(
    client: TestClient, registrar: FakeRegistrar, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server has no ``.aegis/deploy.yml``: its address is the one the
    deploy stamped (``SERVER_HOST``)."""
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: {})
    monkeypatch.setattr(settings, "SERVER_HOST", "198.51.100.4")
    new = client.get(f"{RECORDS}/new").text
    assert one(new, "input[name=value]").get("placeholder") == "198.51.100.4"
    client.post(RECORDS, data={"host": "overseer", "type": "A"})
    assert registrar.records[-1].value == "198.51.100.4"


def test_an_edit_changes_the_record_in_place(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    """Re-pointing a record keeps it (its id): no moment without it, as a
    delete and an add would leave."""
    audit = recording(client)
    form = {"host": "www", "type": "A", "value": "198.51.100.9"}
    response = client.post(f"{RECORDS}/2", data=form)
    assert location(response) == PAGE
    assert triggers(response)["toast"]["text"] == (
        "Changed A www.example.com → 198.51.100.9"
    )
    assert [(r.provider_id, r.value) for r in registrar.records] == [
        ("1", SERVER),
        ("2", "198.51.100.9"),
    ]
    (event,) = audit.events
    assert (event["event_type"], event["outcome"]) == ("deploy.dns_edit", "requested")
    assert client.get(f"{RECORDS}/9/edit").status_code == 404
    assert client.post(f"{RECORDS}/9", data=form).status_code == 404


def test_an_edit_saves_the_type_ttl_and_priority_it_was_given(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    registrar.records.append(MAIL)
    form = {"host": "@", "type": "MX", "value": "mx2.example.net"}
    client.post(f"{RECORDS}/3", data=form | {"ttl": "3600", "priority": "10"})
    assert registrar.records[-1] == RetrievedRecord(
        "3", "", "MX", "mx2.example.net", 3600, 10
    )


def test_a_records_priority_is_listed(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    """What the form sets, the list shows: an MX record's priority, none
    for a record without one (the adapter drops Porkbun's 0 for those)."""
    registrar.records.append(MAIL)
    rows = _rows(client)
    assert [text(row["Priority"]) for row in rows] == ["-", "-", "10"]


@pytest.mark.parametrize(
    ("form", "why"),
    [
        ({"type": "TXT"}, "A TXT record needs its value."),
        ({"type": "A", "ttl": "soon"}, "TTL must be a whole number."),
    ],
)
def test_a_record_it_cannot_take_comes_back_saying_why(
    client: TestClient, registrar: FakeRegistrar, form: dict[str, str], why: str
) -> None:
    """The form, holding what was typed; nothing added, and audited."""
    audit = recording(client)
    response = client.post(RECORDS, data=form | {"host": "mail"})
    assert response.status_code == 422
    assert why in text(one(response.text, "form"))
    assert one(response.text, "input[name=host]").get("value") == "mail"
    assert registrar.records == [APEX, WWW]
    assert audit.events[0]["outcome"] == "refused"


def test_a_delete_is_confirmed_then_audited(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    audit = recording(client)
    confirm = client.get(f"{RECORDS}/2/confirm-delete").text
    assert text(one(confirm, "h2")) == "Delete A www.example.com?"
    assert f"It stops pointing at {SERVER}." in confirm
    assert one(confirm, "[hx-delete]").get("hx-delete") == f"{RECORDS}/2"
    assert client.delete(f"{RECORDS}/2").status_code == 204
    assert registrar.records == [APEX]
    (event,) = audit.events
    assert (event["event_type"], event["outcome"]) == (
        "deploy.dns_delete",
        "requested",
    )
    assert client.get(f"{RECORDS}/2/confirm-delete").status_code == 404


def test_deleting_the_wildcard_spares_the_named_records(
    client: TestClient, registrar: FakeRegistrar
) -> None:
    """Only names without their own record go; www keeps resolving."""
    registrar.records.append(
        RetrievedRecord(
            provider_id="9", host="*", type="CNAME", value="park.example.net", ttl=600
        )
    )
    confirm = client.get(f"{RECORDS}/9/confirm-delete").text
    assert "Subdomains without their own record stop resolving." in confirm


def _says_why(client: TestClient, says: str) -> list[str | None]:
    """The card says ``says``; where it leads."""
    card = one(page_html(client, PAGE), "#deployments-dns")
    assert says in text(card)
    return [a.get("href") for a in select(card, "a")]


def test_without_the_registrars_keys_the_card_leads_to_them(
    client: TestClient, store: FakeStore
) -> None:
    store.values.clear()
    assert _says_why(client, "Set the Porkbun keys") == [f"{actions.PAGE}/settings"]


def test_without_a_domain_the_card_asks_for_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BASE_DOMAIN", None)
    assert _says_why(client, "Set BASE_DOMAIN") == []


def test_a_registrar_that_refuses_is_quoted(
    client: TestClient, registrar: FakeRegistrar, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = "API ACCESS is off for example.com"

    async def refused(domain: str) -> Any:
        raise RuntimeError(said)

    monkeypatch.setattr(registrar, "list_dns_records", refused)
    assert _says_why(client, said) == []
