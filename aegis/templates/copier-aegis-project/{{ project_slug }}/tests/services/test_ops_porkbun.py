"""The Porkbun adapter's DNS edit: the record keeps its id, its fields
replaced, as Porkbun's ``/dns/edit/<domain>/<id>`` takes them."""

from typing import Any

import httpx
import pytest

from app.core import secrets
from app.core.config import settings
from app.services.ops import dns
from app.services.ops.adapters.porkbun import (
    PorkbunAdapter,
    PorkbunDomainNotAccessibleError,
)
from app.services.ops.adapters.porkbun_keys import SECRETS
from app.services.ops.adapters.porkbun_records import relative_host
from app.services.ops.types import DnsRecord
from app.services.system import hosting
from tests._cli import invoke
from tests._fake_dns import answering
from tests._secret_settings import secret_settings

IP = "198.51.100.9"


def _posting(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]
) -> list[tuple[str, dict[str, Any]]]:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def post(self: PorkbunAdapter, path: str, payload: dict[str, Any]) -> Any:
        sent.append((path, payload))
        return answer

    monkeypatch.setattr(PorkbunAdapter, "_post", post)
    return sent


async def test_an_edit_replaces_the_records_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _posting(monkeypatch, {"status": "SUCCESS"})
    record = DnsRecord(host="www", type="A", value="198.51.100.9", ttl=300)
    await PorkbunAdapter().edit_dns_record("example.com", "42", record)
    assert sent == [
        (
            "/dns/edit/example.com/42",
            {"name": "www", "type": "A", "content": "198.51.100.9", "ttl": "600"},
        )
    ]


async def test_a_refused_edit_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    _posting(monkeypatch, {"status": "ERROR", "message": "Invalid record id."})
    record = DnsRecord(host="", type="A", value="198.51.100.9")
    with pytest.raises(RuntimeError, match="Invalid record id."):
        await PorkbunAdapter().edit_dns_record("example.com", "42", record)


async def test_a_listed_priority_is_only_where_its_type_has_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Porkbun answers a priority of 0 for every type; only MX and SRV use
    one, so the CLI's list and Overseer's both show none for the rest."""

    async def retrieve(self: PorkbunAdapter, domain: str) -> list[dict[str, Any]]:
        row = {"id": "1", "name": "example.com", "content": "x", "ttl": "600"}
        return [row | {"type": "A", "prio": "0"}, row | {"type": "MX", "prio": "10"}]

    monkeypatch.setattr(PorkbunAdapter, "_retrieve_raw", retrieve)
    found = await PorkbunAdapter().list_dns_records("example.com")
    assert [(r.type, r.priority) for r in found] == [("A", None), ("MX", 10)]


async def test_a_create_reuses_a_record_already_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Porkbun lists names fully qualified; a record matching one by type,
    host and value is reused, and only the new one is created."""

    async def retrieve(self: PorkbunAdapter, domain: str) -> list[dict[str, Any]]:
        return [{"id": "7", "name": "www.example.com", "type": "A", "content": IP}]

    monkeypatch.setattr(PorkbunAdapter, "_retrieve_raw", retrieve)
    sent = _posting(monkeypatch, {"status": "SUCCESS", "id": 99})
    made = await PorkbunAdapter().create_dns_records(
        "example.com",
        [
            DnsRecord(host="www", type="A", value=IP),
            DnsRecord(host="overseer", type="A", value=IP),
            DnsRecord(host="www", type="A", value="192.0.2.1"),
            DnsRecord(host="www", type="TXT", value=IP),
        ],
    )
    assert {path for path, _ in sent} == {"/dns/create/example.com"}
    assert [(new["name"], new["type"]) for _, new in sent] == [
        ("overseer", "A"),
        ("www", "A"),
        ("www", "TXT"),
    ]
    assert [m.provider_id for m in made] == ["7", "99", "99", "99"]


@pytest.mark.parametrize(
    ("answer", "kept_as"),
    [
        ({"status": "SUCCESS", "id": 99}, ("99", False)),
        # What it says of one that is there already.
        ({"status": "SUCCESS", "id": {"code": "EXISTS"}}, ("", True)),
        ({"status": "ERROR", "message": "Bad value."}, None),
    ],
)
async def test_what_porkbun_says_to_a_new_record(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any], kept_as: Any
) -> None:
    async def none(self: PorkbunAdapter, domain: str) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(PorkbunAdapter, "_retrieve_raw", none)
    sent = _posting(monkeypatch, answer)
    mail = DnsRecord(host="", type="mx", value="mx.example.com", ttl=900, priority=10)
    making = PorkbunAdapter().create_dns_records("example.com", [mail])

    if kept_as is None:
        with pytest.raises(RuntimeError, match="Bad value."):
            await making
    else:
        assert [(m.provider_id, m.reused) for m in await making] == [kept_as]
    assert sent[0][1] == {
        "name": "",
        "type": "MX",
        "content": "mx.example.com",
        "ttl": "900",
        "prio": "10",
    }


@pytest.mark.parametrize(
    ("status", "body", "refusal"),
    [
        (200, {"status": "SUCCESS"}, None),
        # Gone already is as good as deleted.
        (200, {"status": "ERROR", "message": "Record not found"}, None),
        (400, {}, None),
        (200, {"status": "ERROR", "message": "Try later"}, RuntimeError),
        (403, {}, PorkbunDomainNotAccessibleError),
        (404, {}, PorkbunDomainNotAccessibleError),
        (500, {}, httpx.HTTPStatusError),
    ],
)
async def test_a_delete_is_done_or_says_why_not(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    body: dict[str, str],
    refusal: type[Exception] | None,
) -> None:
    asked = answering(monkeypatch, httpx.Response(status, json=body))
    adapter = PorkbunAdapter(api_key="pk", secret_key="sk")

    if refusal:
        with pytest.raises(refusal):
            await adapter.delete_dns_record("example.com", "42")
    else:
        await adapter.delete_dns_record("example.com", "42")

    assert [request.url.path for request in asked] == [
        "/api/json/v3/dns/delete/example.com/42"
    ]
    assert b'"secretapikey":"sk"' in asked[0].content


async def test_without_both_keys_porkbun_is_not_asked() -> None:
    with secret_settings("PORKBUN_API_KEY", "PORKBUN_SECRET_KEY") as said:
        said.PORKBUN_API_KEY = "pk"

        with pytest.raises(RuntimeError, match="credentials missing"):
            await PorkbunAdapter().list_dns_records("example.com")


@pytest.mark.parametrize(
    ("status", "told"),
    [
        (200, secrets.SecretUncheckedError),  # and an error in what it says
        (400, secrets.SecretRejectedError),
        (401, secrets.SecretRejectedError),
        (403, secrets.SecretRejectedError),
        (500, secrets.SecretUncheckedError),
    ],
)
async def test_a_key_is_refused_only_where_porkbun_says_so(
    monkeypatch: pytest.MonkeyPatch, status: int, told: type[Exception]
) -> None:
    answering(monkeypatch, httpx.Response(status, json={"status": "ERROR"}))
    with secret_settings("PORKBUN_SECRET_KEY") as said:
        said.PORKBUN_SECRET_KEY = "sk"
        verify = SECRETS[0].verify
        assert verify is not None

        with pytest.raises(told):
            await verify("pk")


@pytest.mark.parametrize(
    ("host", "relative"),
    [
        ("send.app", "send.app"),
        ("send.app.Example.com", "send.app"),
        ("EXAMPLE.com", ""),
        ("notexample.com", "notexample.com"),
        ("@", ""),
        ("", ""),
    ],
)
def test_a_host_is_kept_without_its_domain(host: str, relative: str) -> None:
    assert relative_host(host, "example.com") == relative


# --- The domain's records, as ``dns`` changes them ----------------------------


class Porkbun:
    """What the registrar holds: a name, a type and a value by id."""

    def __init__(self) -> None:
        self.rows = {
            "1": ("example.com", "A", IP),
            "2": ("www.example.com", "A", IP),
            "3": ("www.example.com", "TXT", "hello"),
        }

    async def post(self, path: str, sent: dict[str, Any]) -> dict[str, Any]:
        _, verb, domain, *of = path.strip("/").split("/")
        assert domain == "example.com"
        if verb == "create":
            self.rows["4"] = (sent["name"], sent["type"], sent["content"])
        if verb == "delete":
            del self.rows[of[0]]
        rows = [
            {"id": i, "name": name, "type": kind, "content": value, "ttl": "600"}
            for i, (name, kind, value) in self.rows.items()
        ]
        return {"status": "SUCCESS", "id": 4, "records": rows}


@pytest.fixture
def porkbun(monkeypatch: pytest.MonkeyPatch) -> Porkbun:
    """The registrar of example.com, whose server is at ``IP``."""
    held = Porkbun()
    monkeypatch.setattr(PorkbunAdapter, "_post", lambda _, *sent: held.post(*sent))
    monkeypatch.setattr(settings, "BASE_DOMAIN", " Example.com ")
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: {"server": {"host": IP}})
    return held


@pytest.mark.usefixtures("porkbun")
@pytest.mark.parametrize(
    ("said", "made"),
    [
        (("App",), ("app", "A", IP)),
        (("@", "a", " 192.0.2.1 "), ("", "A", "192.0.2.1")),
        (("cdn", "cname", "x.example.net"), ("cdn", "CNAME", "x.example.net")),
        # Only an A record is at the server.
        (("cdn", "cname"), None),
    ],
)
def test_a_record_is_made_of_what_was_typed(
    said: tuple[str, ...], made: tuple[str, str, str] | None
) -> None:
    if made is None:
        with pytest.raises(ValueError, match="CNAME record needs its value"):
            dns.record(*said)
        return
    record = dns.record(*said)
    assert (record.host, record.type, record.value) == made


def test_before_a_deploy_an_a_record_asks_for_its_ip(
    monkeypatch: pytest.MonkeyPatch, porkbun: Porkbun
) -> None:
    monkeypatch.setattr(hosting, "deploy_config", lambda *_: {})
    monkeypatch.setattr(settings, "SERVER_HOST", None)
    with pytest.raises(ValueError, match="needs its IP"):
        dns.record("app")
    monkeypatch.setattr(settings, "SERVER_HOST", "192.0.2.9")
    assert dns.record("app").value == "192.0.2.9"


@pytest.mark.parametrize(
    ("typed", "code", "added", "removed"),
    [
        ("set app", 0, {("app", "A", IP)}, set()),
        ("set app --ip 192.0.2.1", 0, {("app", "A", "192.0.2.1")}, set()),
        ("set app -t cname -c x.net", 0, {("app", "CNAME", "x.net")}, set()),
        ("set www", 0, set(), set()),  # there already
        ("set app --type CNAME", 1, set(), set()),
        ("delete www --yes", 0, set(), {"2"}),
        ("delete www -t txt --yes", 0, set(), {"3"}),
        ("delete @ --yes", 0, set(), {"1"}),
        ("delete app --yes", 0, set(), set()),
        ("delete www", 1, set(), set()),  # asked first, and told no
    ],
)
def test_a_command_changes_the_one_record_it_names(
    porkbun: Porkbun, typed: str, code: int, added: set[Any], removed: set[str]
) -> None:
    before = dict(porkbun.rows)

    result = invoke(["dns", *typed.split()], input="n\n")

    assert result.exit_code == code, result.output
    after = porkbun.rows
    assert before.keys() - after.keys() == removed
    assert {after[i] for i in after.keys() - before.keys()} == added
    # One that was there already is said to be reused.
    assert ("created" in result.output) is bool(added)
    assert ("reused" in result.output) is (typed == "set www")


def test_the_records_are_listed_of_one_type_or_all(
    porkbun: Porkbun, monkeypatch: pytest.MonkeyPatch
) -> None:
    every, texts, none = [
        invoke(["dns", "list", *of]).output for of in ([], ["-t", "txt"], ["-t", "MX"])
    ]
    monkeypatch.setattr(settings, "BASE_DOMAIN", "")
    without_a_domain = invoke(["dns", "list"])
    named = invoke(["dns", "list", "--domain", " Example.com "]).output

    assert every.count(IP) == 2 and "hello" in every
    assert every.count(" @ ") == 1 and every.count(" 600 ") == 3
    assert named == every
    assert "hello" in texts and IP not in texts
    assert "No records found for example.com" in none
    assert without_a_domain.exit_code == 1
