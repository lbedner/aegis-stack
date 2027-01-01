"""Tests for the importers (OFX/QFX, QIF, CSV) and the pipeline they share.

Uses the hand-crafted files in ``finance/fixtures``: ``sample_chase.qfx`` has
6 transactions covering debit, credit, a check, a same-day/same-amount pair
with distinct FITIDs, and a messy payee; ``sample_quicken.qif`` has 8, with a
split, a transfer and an identical same-day pair.
"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
import os
from pathlib import Path
import re
import threading
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.finance.declare import _preview_payload
from app.services.finance.adapters.importers import (
    csv_profiles,
    imports,
    ingest,
    preview,
)
from app.services.finance.adapters.importers.base import (
    ImportResult,
    ParsedTransaction,
    compute_import_hash,
)
from app.services.finance.adapters.importers.classify import plan_transactions
from app.services.finance.adapters.importers.csv_profiles import UnknownCsvLayoutError
from app.services.finance.adapters.importers.ofx import parse_ofx
from app.services.finance.adapters.importers.plan import ImportPlan
from app.services.finance.adapters.importers.qif import _parse_qif_date, parse_qif
from app.services.finance.adapters.importers.queries import transactions_by_id
from app.services.finance.models import (
    FinanceAccount,
    FinanceCategory,
    FinanceCategoryAlias,
    FinanceImportBatch,
    FinanceImportBatchRow,
    FinanceImportProfile,
    FinanceTransaction,
    FinanceTransactionSplit,
)
from app.services.finance.seeds.seed import CSV_IMPORT_PROFILES, DEFAULT_CURRENCIES
from app.services.finance.service import FinanceService
from app.services.finance.utils import current_date, normalize_payee
from tests._services import Reruns
from tests._session import in_turn, rows_of, statements
from tests.services._finance_factories import seed_account

_FIXTURES = Path(__file__).parent / "finance" / "fixtures"


def _file(name: str) -> bytes:
    return (_FIXTURES / name).read_bytes()


def _qfx() -> bytes:
    return _file("sample_chase.qfx")


def _qif() -> bytes:
    return _file("sample_quicken.qif")


@pytest.fixture
async def account(svc: FinanceService) -> FinanceAccount:
    return await seed_account(svc, name="Chase Checking")


def _row(**fields: Any) -> ParsedTransaction:
    """One parsed row, as a parser hands it over."""
    least = {
        "date": date(2026, 7, 1),
        "amount": -4_500,
        "name": "Corner Bistro",
        "source": "qif",
    }
    return ParsedTransaction(**least | fields)


async def _ingest(
    db: AsyncSession,
    rows: list[ParsedTransaction],
    account: FinanceAccount | None,
    *,
    file_bytes: bytes | None = None,
) -> ImportResult:
    """Import ``rows`` as a file of its own, or as the bytes given. Without an
    account, each row goes to the one it names."""
    return await imports.ingest_transactions(
        db,
        owner_user_id=1,
        source_type="qif",
        file_name="export.qif",
        file_bytes=file_bytes or os.urandom(8),
        parsed=rows,
        default_account_id=account.id if account else None,
        auto_create_accounts=account is None,
    )


@contextmanager
def _loaded(model: type[Any]) -> Iterator[list[Any]]:
    """The ``model`` rows made into objects from the database in the block."""
    rows: list[Any] = []

    def keep(_session: Any, instance: Any) -> None:
        if isinstance(instance, model):
            rows.append(instance)

    event.listen(Session, "loaded_as_persistent", keep)
    try:
        yield rows
    finally:
        event.remove(Session, "loaded_as_persistent", keep)


def _whose(
    account: FinanceAccount | None, file_name: str, file_bytes: bytes
) -> dict[str, Any]:
    return {
        "owner_user_id": 1,
        "file_name": file_name,
        "file_bytes": file_bytes,
        "account_id": account.id if account else None,
    }


async def _import(
    db: AsyncSession,
    account: FinanceAccount | None,
    data: bytes,
    name: str = "q.qif",
) -> ImportResult:
    return await imports.import_file(db, **_whose(account, name, data))


async def _preview(
    db: AsyncSession,
    account: FinanceAccount | None,
    data: bytes,
    name: str = "q.qif",
) -> imports.ImportPlan:
    return await imports.preview_file(db, **_whose(account, name, data))


async def _ledger(svc: FinanceService) -> list[FinanceTransaction]:
    rows, total = await svc.list_transactions(owner_user_id=1)
    assert total == len(rows)
    return rows


class TestNormalizePayee:
    def test_normalizes(self) -> None:
        # NFKD fold: accented and plain spellings collapse to one key.
        assert normalize_payee("  Café   Münchén!! ") == "CAFE MUNCHEN"
        assert normalize_payee("Cafe Munchen") == "CAFE MUNCHEN"
        assert normalize_payee("WHOLE FOODS MKT #123") == "WHOLE FOODS MKT 123"
        assert normalize_payee(None) == ""


class TestParseOfx:
    def test_parses_six_with_correct_signs_and_cents(self) -> None:
        parsed = parse_ofx(_qfx(), source="qfx")
        assert len(parsed) == 6
        by_id = {p.external_id: p for p in parsed}
        assert by_id["F001"].amount == -14230  # debit -> negative
        assert by_id["F002"].amount == 320000  # credit -> positive
        assert by_id["F003"].amount == -8999
        assert by_id["F003"].check_number == "1042"
        assert by_id["F004"].amount == -650
        assert all(p.external_id_source == "fitid" for p in parsed)
        assert by_id["F001"].account_key == "1234567890"

    def test_a_statement_with_no_transactions_is_empty(self) -> None:
        quiet = re.sub(rb"<BANKTRANLIST>.*</BANKTRANLIST>", b"", _qfx(), flags=re.S)

        assert parse_ofx(quiet) == []


class TestTheSameFileAgain(Reruns):
    writes = (
        FinanceTransaction,
        FinanceTransactionSplit,
        FinanceCategory,
        FinanceImportBatch,
        FinanceImportBatchRow,
    )

    async def given(self, db: AsyncSession) -> None:
        self.account = await seed_account(FinanceService(db))

    async def run(self, db: AsyncSession) -> None:
        await _import(db, self.account, _qif())

    async def test_it_is_told_as_the_first_time(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> None:
        first = await _import(async_db_session, account, _qif())
        again = await _import(async_db_session, account, _qif())

        assert again.batch_id == first.batch_id
        assert (again.rows_inserted, again.rows_duplicate) == (0, 8)

    async def test_submitted_twice_at_once_it_lands_on_the_first(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A double-click on Import: the early identical-file check can MISS -
        the first run's commit isn't visible yet - and the loser then crashed
        the whole job on ``uq_finance_importbatch_file`` (confirmed live). The
        batch insert falls back to the winner instead of raising."""
        first = await _ingest(async_db_session, [_row()], account, file_bytes=b"same")
        assert first.rows_inserted == 1

        # Patched on ``ingest``, not on ``imports``: ``ingest_transactions``
        # lives there and looks the helper up in its OWN module, so patching
        # the re-export would leave the real one running.
        real = ingest._prior_batch
        misses = [None]

        async def miss_once(
            db: AsyncSession, **asked: Any
        ) -> FinanceImportBatch | None:
            return misses.pop() if misses else await real(db, **asked)

        monkeypatch.setattr(ingest, "_prior_batch", miss_once)

        second = await _ingest(async_db_session, [_row()], account, file_bytes=b"same")

        assert misses == []
        assert second.batch_id == first.batch_id
        assert (second.rows_inserted, second.rows_duplicate) == (0, 1)
        assert len(await _ledger(svc)) == 1


class TestTheSameRowsInAnotherFile(Reruns):
    """Other bytes, so the file is not known and every row is looked up. The
    file names its accounts: they are found again, not made again."""

    writes = (FinanceTransaction, FinanceAccount)

    async def given(self, db: AsyncSession) -> None:
        await _seed_csv_profiles(db)
        self.data = _file("sample_quicken_all.csv")

    async def run(self, db: AsyncSession) -> None:
        self.data += b"\n"
        result = await _import(db, None, self.data, "all.csv")
        assert result.rows_inserted + result.rows_duplicate == 5


class TestImportPipeline:
    async def test_import_inserts_with_correct_signs(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        result = await _import(async_db_session, account, _qfx(), "sample_chase.qfx")

        assert (result.rows_total, result.rows_inserted) == (6, 6)
        assert result.rows_duplicate == 0
        amounts = {t.external_id: t.amount for t in await _ledger(svc)}
        assert len(amounts) == 6
        assert amounts["F001"] == -14230
        assert amounts["F002"] == 320000

    async def test_import_logs_counts_and_leaves_payees_out(
        self,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """One import logs how many rows it read, planned and wrote.
        A preview writes nothing and logs none of those events. No payee
        from the file is in the log."""
        import structlog

        data = _qfx()
        payees = (
            "WHOLE FOODS MKT",
            "ACME CORP PAYROLL",
            "BLUE BOTTLE 12",
            "CAFE*MUNCHEN",
        )
        with structlog.testing.capture_logs() as preview_logs:
            await _preview(async_db_session, account, data, "sample_chase.qfx")
        assert not [
            entry
            for entry in preview_logs
            if str(entry.get("event", "")).startswith("finance.import.")
        ]

        with structlog.testing.capture_logs() as logs:
            result = await _import(async_db_session, account, data, "sample_chase.qfx")

        by_event = {
            entry["event"]: entry
            for entry in logs
            if str(entry.get("event", "")).startswith("finance.import.")
        }
        assert set(by_event) == {
            "finance.import.started",
            "finance.import.planned",
            "finance.import.finished",
        }
        started = by_event["finance.import.started"]
        planned = by_event["finance.import.planned"]
        finished = by_event["finance.import.finished"]
        assert started["source"] == "qfx"
        assert started["rows"] == result.rows_total == 6
        assert planned["add"] == result.rows_inserted == 6
        assert planned["edit"] == result.rows_updated == 0
        assert planned["already"] == result.rows_duplicate == 0
        assert finished["added"] == result.rows_inserted
        assert finished["edited"] == result.rows_updated
        assert finished["skipped"] == result.rows_skipped
        assert finished["seconds"] >= 0
        logged = repr(logs)
        for payee in payees:
            assert payee not in logged
        assert "sample_chase.qfx" not in logged
        assert account.name not in logged

    @pytest.mark.parametrize(
        ("name", "first", "then", "inserted", "duplicate"),
        [
            # Known by the bank's ids: F006 becomes a brand-new F007.
            (
                "c.qfx",
                _qfx(),
                _qfx().replace(b"<FITID>F006", b"<FITID>F007"),
                1,
                5,
            ),
            # Known by what they say.
            (
                "q.qif",
                _qif(),
                _qif()
                + b"D07/09/2026\nT-15.00\nPNew Cafe\n^\nD07/10/2026\nT-20.00\nPNew Store\n^\n",
                2,
                8,
            ),
        ],
    )
    async def test_an_overlapping_file_adds_only_its_new_rows(
        self,
        name: str,
        first: bytes,
        then: bytes,
        inserted: int,
        duplicate: int,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        before = await _import(async_db_session, account, first, name)

        result = await _import(async_db_session, account, then, name)

        assert (result.rows_inserted, result.rows_duplicate) == (inserted, duplicate)
        kept = await rows_of(async_db_session, FinanceTransaction)
        assert len(kept) == before.rows_inserted + inserted

    async def test_an_empty_field_is_not_an_edit(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> None:
        """A statement whose memo column is blank re-imports as "already
        have", not as 235 rows "changed in place": an empty cell and a
        missing one are the same absence."""
        await _ingest(async_db_session, [_row()], account)

        result = await _ingest(async_db_session, [_row(memo="")], account)

        assert (result.rows_updated, result.rows_inserted) == (0, 0)

    async def test_edited_row_updates_in_place_instead_of_duplicating(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """An edit in the source app (payee/category/memo) must UPDATE the
        existing transaction. The content hash covers those fields, so
        without lane 3 a re-export lands the same money twice."""
        await _ingest(async_db_session, [_row(category_hint="Dining")], account)
        (before,) = await _ledger(svc)
        dining = before.category_id
        edited = {
            "name": "RENAMED BY USER",
            "category_hint": "Bills & Utilities:Water",
            "memo": "edited memo",
        }

        result = await _ingest(async_db_session, [_row(**edited)], account)
        # The hash is restamped, so the NEXT import sees a plain duplicate.
        again = await _ingest(async_db_session, [_row(**edited)], account)

        assert (result.rows_updated, result.rows_inserted) == (1, 0)
        assert (again.rows_updated, again.rows_duplicate) == (0, 1)
        (touched,) = await _ledger(svc)  # no second copy of the money
        assert touched.id == before.id
        assert (touched.name, touched.memo) == ("RENAMED BY USER", "edited memo")
        assert touched.category_id not in (None, dining)

    async def test_ambiguous_same_day_same_amount_rows_are_not_merged(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> None:
        """Two same-day, same-amount charges are indistinguishable once a
        payee is edited, so lane 3 must refuse to guess and insert."""
        twins = [_row(name=f"Corner Bistro {n}") for n in (1, 2)]
        await _ingest(async_db_session, twins, account)

        result = await _ingest(
            async_db_session, [_row(name="Corner Bistro RENAMED")], account
        )

        assert (result.rows_updated, result.rows_inserted) == (0, 1)

    async def test_ingest_query_count_is_flat_in_row_count(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Ingest preloads dedup lanes + memoizes categories, so its SELECT
        count does not grow with the number of rows (guards the old per-row
        find_transaction + resolve_category_alias N+1)."""

        async def _count(label: str, n: int) -> int:
            account = await seed_account(svc, name=f"Acct {label}")
            # Distinct external_ids (LANE 1) with a shared category string so
            # the alias cache is exercised across every row.
            rows = [
                _row(
                    amount=-100 - i,
                    external_id=f"{label}-{i}",
                    external_id_source="fitid",
                    name=f"Payee {i}",
                    category_hint="Groceries",
                )
                for i in range(n)
            ]
            with statements("SELECT") as selects:
                await _ingest(async_db_session, rows, account)
            return len(selects)

        small = await _count("small", 3)
        large = await _count("large", 30)

        # 10x the rows must not mean 10x the SELECTs. Reads are the sha-check,
        # account resolve, dedup preload, and the first category lookup - all
        # independent of row count.
        assert 0 < small
        assert large <= small + 1, f"query count grew with rows: {small} -> {large}"

    async def test_planning_loads_only_the_rows_it_edits(
        self, account: FinanceAccount, async_db_session: AsyncSession
    ) -> None:
        """An account holds years of rows and a statement touches few: finding
        duplicates reads columns, and only an edited row becomes an object."""
        history = [_row(amount=-100 - i, name=f"Payee {i}") for i in range(200)]
        await _ingest(async_db_session, history, account)
        stored = await rows_of(async_db_session, FinanceTransaction)
        (renamed_id,) = [row.id for row in stored if row.name == "Payee 0"]

        async def _plan(rows: list[ParsedTransaction]) -> tuple[ImportPlan, list[int]]:
            # Or the session hands back the rows it holds, and loads none.
            async_db_session.expunge_all()
            with _loaded(FinanceTransaction) as loaded:
                plan = await plan_transactions(
                    async_db_session,
                    owner_user_id=1,
                    parsed=rows,
                    default_account_id=account_id,
                )
            return plan, [row.id for row in loaded]

        account_id = account.id
        again = [row.model_copy() for row in history[1:4]]
        plan, loaded = await _plan([*again, _row(amount=-9_999)])
        assert (plan.count("duplicate"), plan.count("inserted")) == (3, 1)
        assert loaded == []

        plan, loaded = await _plan([*again, _row(amount=-100, name="Renamed")])
        assert (plan.count("duplicate"), plan.count("updated")) == (3, 1)
        assert loaded == [renamed_id]
        assert set(plan.existing_by_id) == {renamed_id}


class TestImportHashRecipe:
    def test_hash_is_pinned(self) -> None:
        """Guards accidental recipe drift - a change silently breaks dedup for
        every existing import, so this value must never change unintentionally."""
        assert (
            compute_import_hash(
                account_id=42,
                txn_date=date(2026, 7, 1),
                amount_cents=-4599,
                payee="Blue Bottle",
                memo="coffee",
                check_number=None,
                within_day_ordinal=0,
            )
            == "a015a1bde36843f9d7c2cfee0bd4bea839500536cd58196d3153caec29b4f74d"
        )


class TestParseQif:
    def test_parses_eight_with_splits_and_transfer(self) -> None:
        parsed = parse_qif(_qif(), source="qif")
        assert len(parsed) == 8
        assert all(p.external_id is None for p in parsed)  # LANE 2
        by_payee = {p.name: p for p in parsed}
        assert by_payee["Blue Bottle Coffee"].amount == -4599
        assert by_payee["ACME Payroll"].amount == 320000
        assert by_payee["Comcast"].check_number == "1055"
        # split parent: 3 legs summing to the parent
        supermarket = by_payee["Supermarket"]
        assert len(supermarket.splits) == 3
        assert sum(s.amount for s in supermarket.splits) == supermarket.amount
        # transfer marker captured but not paired here
        transfer = by_payee["Transfer to Savings"]
        assert transfer.transfer_hint == "[Savings]"
        assert transfer.category_hint is None

    def test_investment_qif_rejected(self) -> None:
        with pytest.raises(ValueError, match="investment QIF"):
            parse_qif(b"!Type:Invst\nD07/01/2026\n^\n", source="qif")

    def test_two_digit_year_pivots_correctly(self) -> None:
        """2-digit QIF years: apostrophe => 2000s; else pivot on 69 so legacy
        1900s dates don't jump to the 2000s."""
        assert _parse_qif_date("12/31/99") == date(1999, 12, 31)  # legacy 1900s
        assert _parse_qif_date("1/5'20") == date(2020, 1, 5)  # apostrophe => 2000s
        assert _parse_qif_date("7/8/26") == date(2026, 7, 8)  # <=68 => 2000s
        assert _parse_qif_date("01/02/2026") == date(2026, 1, 2)  # 4-digit as-is


class TestQifImport:
    async def test_import_splits_ordinals_categories(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        dining = FinanceCategory(slug="dining", name="Dining", classification="expense")
        async_db_session.add(dining)
        await async_db_session.flush()
        async_db_session.add(
            FinanceCategoryAlias(
                category_id=dining.id, alias_text="Dining", normalized_alias="DINING"
            )
        )

        result = await _import(async_db_session, account, _qif())

        assert result.rows_inserted == 8
        txns = await _ledger(svc)
        assert len(txns) == 8
        by_name = {t.name: t for t in txns}

        # identical same-day rows both import via distinct ordinals
        parking = [t.within_day_ordinal for t in txns if t.name == "Parking Garage"]
        assert sorted(parking) == [0, 1]

        # split parent flagged + 3 legs summing to parent cents
        supermarket = by_name["Supermarket"]
        assert supermarket.is_split is True
        splits = await rows_of(async_db_session, FinanceTransactionSplit)
        assert {s.parent_transaction_id for s in splits} == {supermarket.id}
        assert len(splits) == 3
        assert sum(s.amount for s in splits) == -10000

        # alias-matched rows got the seeded category; unknown hints now
        # CREATE a category (the user's own curation is not droppable data).
        for name in ("Blue Bottle Coffee", "Gym Membership"):
            assert by_name[name].category_id == dining.id
        assert by_name["Comcast"].category_id not in (None, dining.id)


# ---------------------------------------------------------------------------
# CSV (profile-driven)
# ---------------------------------------------------------------------------


def _profiles() -> list[FinanceImportProfile]:
    return [FinanceImportProfile(is_system=True, **p) for p in CSV_IMPORT_PROFILES]


async def _seed_csv_profiles(session: AsyncSession) -> None:
    # Profiles reference a currency (FK), so seed currencies first - matching
    # production seed order. get_or_create is idempotent for callers that
    # already have.
    svc = FinanceService(session)
    for currency in DEFAULT_CURRENCIES:
        await svc.get_or_create_currency(currency["code"])
    session.add_all(_profiles())
    await session.flush()


@pytest.fixture
async def layouts(async_db_session: AsyncSession) -> None:
    await _seed_csv_profiles(async_db_session)


class TestCsvProfiles:
    @pytest.mark.parametrize(
        ("file", "layout", "header_index", "count", "expected"),
        [
            # A charge is reported as +120.50.
            (
                "sample_amex.csv",
                "American Express",
                0,
                2,
                {"GOURMET RESTAURANT": {"amount": -12050}},
            ),
            (
                "sample_chase_cc.csv",
                "Chase Credit Card",
                0,
                2,
                {
                    "WHOLE FOODS MKT": {"amount": -4500},
                    "ONLINE PAYMENT THANK YOU": {"amount": 50000},
                },
            ),
            (
                "sample_chase_checking.csv",
                "Chase Checking",
                0,
                3,
                {
                    "PAYROLL DIRECT DEP": {"amount": 320000},
                    "CHECK PAYMENT": {"amount": -12000, "check_number": "1055"},
                },
            ),
            # The report has a title and a spacer before the header. The
            # running balance is as it stands, not signed as the amounts are.
            (
                "sample_quicken_mac.csv",
                "Quicken Mac Register",
                2,
                3,
                {
                    "Mortgage Co": {"amount": -122300, "running_balance": 500000},
                    "Pension Deposit": {"amount": 97035},
                    "City Water": {"check_number": "1055", "running_balance": 592535},
                },
            ),
            # A single-account register omits Scheduled (and has no Account
            # column). An optional column must not gate detection. The leading
            # ``Balance:`` line has no date, so it is skipped.
            (
                "sample_quicken_register_single.csv",
                "Quicken Mac Register",
                6,
                3,
                {
                    "Employer Payroll": {"amount": 300000, "account_key": None},
                    "City Water": {"check_number": "1102", "account_key": None},
                    "Card Payment": {"running_balance": -1015890, "account_key": None},
                },
            ),
            # Each row names its account. The summary lines at the foot are
            # not rows.
            (
                "sample_quicken_all.csv",
                "Quicken All Transactions",
                7,
                5,
                {
                    "Employer Payroll": {"amount": 500000, "account_key": "CHECKING"},
                    "Amex Payment": {"account_key": "AMEX CARD"},
                },
            ),
            # Quicken added a leading "Scheduled" column. Detection matched on
            # the exact number of columns, so one more rejected the whole
            # file; columns are read by name, so an extra one is harmless.
            (
                "sample_quicken_all_scheduled.csv",
                "Quicken All Transactions",
                7,
                4,
                {
                    "Employer Payroll": {"amount": 500000},
                    "Whole Foods": {"account_key": "CHECKING"},
                    "Portasoft": {"amount": -3893},
                },
            ),
        ],
    )
    def test_a_layout_is_known_by_its_header_and_read(
        self,
        file: str,
        layout: str,
        header_index: int,
        count: int,
        expected: dict[str, dict[str, Any]],
    ) -> None:
        profile, index = csv_profiles.detect_profile(_file(file), _profiles())
        assert profile is not None
        assert (profile.name, index) == (layout, header_index)

        parsed = csv_profiles.parse_csv(_file(file), profile, header_index=index)

        assert len(parsed) == count
        by_name = {p.name: p for p in parsed}
        found = {
            name: {key: getattr(by_name[name], key) for key in fields}
            for name, fields in expected.items()
        }
        assert found == expected

    def test_unknown_header_returns_none(self) -> None:
        found = csv_profiles.detect_profile(b"Foo,Bar,Baz\n1,2,3\n", _profiles())
        assert found == (None, -1)

    def test_exact_match_wins_over_a_looser_one(self) -> None:
        """A file whose header exactly matches one profile must not be
        claimed by another whose signature merely fits inside it."""
        data = _file("sample_quicken_all.csv")
        profile, _ = csv_profiles.detect_profile(data, list(reversed(_profiles())))
        assert profile is not None and profile.name == "Quicken All Transactions"


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("CHASE SAVINGS", ("savings", "asset")),
        ("TOTAL CHECKING (CHASE)", ("checking", "asset")),
        # "checking" wins over "house" (rule order), so this is a checking asset.
        ("House Bedner Checking", ("checking", "asset")),
        ("Citizens Bank Mortgage", ("loan", "liability")),
        ("READI CASH LOC FLUCTUATING PMT", ("loan", "liability")),
        ("AMEX", ("credit_card", "liability")),
        ("Citi Double Cash Card", ("credit_card", "liability")),
        ("IHEART MEDIA 401K", ("investment", "asset")),
        ("House Bedner", ("property", "asset")),
        # A conventional mortgage is a loan/liability.
        ("CONVENTIONAL", ("loan", "liability")),
        ("Brokerage Placeholder XYZ", ("brokerage", "asset")),
        # Unrecognized -> generic asset for the user to reclassify.
        ("Mystery Account", ("other_asset", "asset")),
    ],
)
def test_an_accounts_name_says_its_kind(name: str, kind: tuple[str, str]) -> None:
    assert imports.infer_account_kind(name) == kind


@pytest.mark.usefixtures("layouts")
class TestCsvPreview:
    """A single-account layout with no target is not an error to throw
    back: the preview says so, and names the layout, so the client can
    ask which account the statement belongs to before anything else."""

    async def test_no_target_previews_as_a_question(
        self, async_db_session: AsyncSession
    ) -> None:
        plan = await _preview(
            async_db_session, None, _file("sample_chase_cc.csv"), "card.csv"
        )

        assert plan.needs_account is True
        assert plan.layout == "Chase Credit Card"
        assert plan.rows_total > 0
        assert plan.rows == []
        shown = await _preview_payload(async_db_session, plan)
        assert (shown.needs_account, shown.layout) == (True, plan.layout)

    async def test_a_targeted_preview_names_layout_and_account(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> None:
        """The review dialog shows "Chase Credit Card layout into Checking"
        so a statement aimed at the wrong account is caught by eye."""
        plan = await _preview(
            async_db_session, account, _file("sample_chase_cc.csv"), "card.csv"
        )
        response = await _preview_payload(async_db_session, plan)

        assert plan.needs_account is False
        assert response.layout == "Chase Credit Card"
        assert response.account_name == account.name
        assert response.needs_account is False

    async def test_accounts_the_file_names_are_not_made(
        self, async_db_session: AsyncSession
    ) -> None:
        """They are shown as new, and a row still to come as skipped."""
        plan = await _preview(
            async_db_session, None, _file("sample_quicken_all_scheduled.csv"), "all.csv"
        )

        assert list(plan.new_accounts) == ["CHECKING"]
        assert all(row.account_id is None or row.account_id < 0 for row in plan.rows)
        shown = await _preview_payload(async_db_session, plan)
        assert shown.inserts_by_account == {"CHECKING (new)": 2}
        assert (shown.rows_skipped, shown.rows_ignored) == (2, 0)
        assert await rows_of(async_db_session, FinanceAccount) == []


@pytest.mark.usefixtures("layouts")
class TestCsvImport:
    async def test_import_records_profile_and_signs(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        result = await _import(
            async_db_session, account, _file("sample_amex.csv"), "amex.csv"
        )

        assert result.rows_inserted == 2
        (batch,) = await rows_of(async_db_session, FinanceImportBatch)
        assert batch.id == result.batch_id
        assert batch.import_profile_id is not None  # detected profile recorded
        assert -12050 in {t.amount for t in await _ledger(svc)}  # the AMEX charge

    async def test_scheduled_rows_are_recorded_but_never_ledgered(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Quicken can export SCHEDULED bills alongside posted ones. They are
        money that has not moved, so they must not reach the ledger - they
        would shift balances and double-count against the projection, which
        already walks the same bills forward from recurring streams.

        Both signals matter: an "Overdue" scheduled row is dated in the
        PAST, so a future-date rule alone would let it through."""
        result = await _import(
            async_db_session, None, _file("sample_quicken_all_scheduled.csv"), "a.csv"
        )

        # The "Scheduled" (future) and "Overdue" (PAST dated) rows are out.
        assert (result.rows_inserted, result.rows_skipped) == (2, 2)
        names = {t.name for t in await _ledger(svc)}
        assert names == {"Employer Payroll", "Whole Foods"}

        # Skipped rows are recorded, not silently dropped.
        rows = await rows_of(async_db_session, FinanceImportBatchRow)
        skipped = [r.reason or "" for r in rows if r.parsed_status == "skipped"]
        assert len(skipped) == 2
        assert all("scheduled" in reason for reason in skipped)

    @in_turn
    async def test_scheduled_rows_do_not_shift_real_rows_hashes(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> None:
        """Held-out rows must be out of the HASH grouping too. If they
        shaped the within-day ordinals, real rows would hash differently
        with and without them, and a later import would duplicate them."""
        both = [_row(), _row(is_scheduled=True)]
        # A future-dated row is held out even with no "scheduled" flag, for
        # sources that carry no such column.
        ahead = [_row(date=current_date() + timedelta(days=30))]

        first, second, third = [
            await _ingest(async_db_session, rows, account)
            for rows in (both, [_row()], ahead)
        ]

        assert (first.rows_inserted, first.rows_skipped) == (1, 1)
        assert (second.rows_inserted, second.rows_duplicate) == (0, 1)
        assert (third.rows_inserted, third.rows_skipped) == (0, 1)

    async def test_import_sets_current_balance_from_running_balance(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A file with a running-balance column (Quicken Mac) sets the account's
        current_balance to the latest-dated row's balance - so net worth
        reflects the import with no separate valuation."""
        await _import(
            async_db_session, account, _file("sample_quicken_mac.csv"), "quicken.csv"
        )

        refreshed = await svc.get_account(account.id, owner_user_id=1)
        assert refreshed is not None
        # Latest date is 7/3/2026 (City Water), balance 5,925.35 - not file
        # order (the 8/1 rows come first) and not the largest balance.
        assert refreshed.current_balance == 592535
        assert refreshed.balance_as_of is not None
        assert refreshed.balance_as_of.date() == date(2026, 7, 3)

    async def test_multi_account_csv_auto_creates_and_routes(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """A multi-account report imports with no account_id: rows route to
        per-name accounts, auto-creating the ones that don't exist yet."""
        result = await _import(
            async_db_session, None, _file("sample_quicken_all.csv"), "all.csv"
        )
        assert result.rows_inserted == 5

        accounts, _ = await svc.list_accounts(owner_user_id=1)
        by_name = {a.name: a for a in accounts}
        # Type/classification inferred from the name.
        assert {n: (a.account_type, a.classification) for n, a in by_name.items()} == {
            "CHECKING": ("checking", "asset"),
            "AMEX CARD": ("credit_card", "liability"),
        }

        async def listed(name: str, **how: bool) -> list[FinanceTransaction]:
            rows, _ = await svc.list_transactions(
                owner_user_id=1, account_id=by_name[name].id, **how
            )
            return rows

        assert len(await listed("CHECKING")) == 2
        # 2 visible: the two identical $45 rows (per-account within-day
        # ordinals keep them distinct rather than colliding as one
        # duplicate). The $200 "Amex Payment" row is categorized Transfer,
        # so the reconcile pass flags it and the register hides it by
        # default, the same as a paired leg - it is money moving between
        # accounts, not card spend.
        assert len(await listed("AMEX CARD")) == 2
        every = await listed("AMEX CARD", include_transfers=True)
        assert len(every) == 3
        assert [t.name for t in every if t.is_transfer] == ["Amex Payment"]

    async def test_an_unknown_header_is_the_same_error_each_time(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        """A failed batch is kept, and must not claim the file hash: the hash
        dedups files that were ingested, and a second try of the same unknown
        bytes hit the unique index as an IntegrityError (a 500) instead of
        the layout message."""
        for _ in range(2):
            with pytest.raises(UnknownCsvLayoutError):
                await _import(
                    async_db_session, account, b"Foo,Bar,Baz\n1,2,3\n", "weird.csv"
                )

        batches = await rows_of(async_db_session, FinanceImportBatch)
        assert [(b.status, b.rows_total) for b in batches] == [("failed", 0)] * 2
        assert await _ledger(svc) == []


# ---------------------------------------------------------------------------
# Pre-commit preview + user-category guard
# ---------------------------------------------------------------------------


def _qif_edited(extra_row: bool = False) -> bytes:
    """``sample_quicken.qif`` with the Blue Bottle row edited in the source
    app (renamed payee, re-categorized) - an unambiguous LANE-3 update on
    re-import - plus, optionally, one genuinely new row."""
    data = _qif().replace(b"PBlue Bottle Coffee", b"PBlue Bottle Cafe")
    data = data.replace(b"Mmorning\nLDining", b"Mmorning\nLCoffee Shops")
    assert b"PBlue Bottle Cafe" in data and b"LCoffee Shops" in data
    if extra_row:
        data += b"D07/20/2026\nT-15.00\nPNew Bakery\nLDining\n^\n"
    return data


class TestImportPreviewAndCategoryGuard:
    """A preview is the commit's own plan, and the commit never overwrites a
    category the user set by hand."""

    @pytest.fixture
    async def imported(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> int | None:
        """The batch that brought in the file each test imports again."""
        first = await _import(async_db_session, account, _qif())
        assert first.rows_inserted == 8
        return first.batch_id

    @pytest.fixture
    async def edited(
        self, async_db_session: AsyncSession, imported: int | None
    ) -> FinanceTransaction:
        """The row that ``_qif_edited`` edits."""
        name = FinanceTransaction.name == "Blue Bottle Coffee"
        row = await async_db_session.exec(select(FinanceTransaction).where(name))
        return row.one()

    async def test_user_set_category_survives_lane3_edit(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
        edited: FinanceTransaction,
    ) -> None:
        user_category = await svc.get_or_create_category_from_hint("Coffee Fund")
        edited.category_id = user_category.id
        edited.category_source = "user"
        async_db_session.add(edited)
        await async_db_session.flush()

        # The preview flags the decision before anything is written...
        plan = await _preview(async_db_session, account, _qif_edited())
        planned = [r.category_action for r in plan.rows if r.status == "updated"]
        assert planned == ["kept"]
        assert edited.category_id == user_category.id  # preview wrote nothing

        # ...and the commit honours the same plan.
        result = await _import(async_db_session, account, _qif_edited())
        assert result.rows_updated == 1
        assert edited.name == "Blue Bottle Cafe"  # labels still update
        assert edited.category_id == user_category.id  # the category does not
        assert edited.category_source == "user"
        rows = await rows_of(async_db_session, FinanceImportBatchRow)
        (reason,) = [r.reason for r in rows if r.parsed_status == "updated"]
        assert imports.CATEGORY_KEPT_NOTE in (reason or "")

    async def test_rule_set_category_still_updates(
        self,
        async_db_session: AsyncSession,
        account: FinanceAccount,
        edited: FinanceTransaction,
    ) -> None:
        assert edited.category_source == "rule"  # came from the import hint
        category_before = edited.category_id

        result = await _import(async_db_session, account, _qif_edited())

        assert result.rows_updated == 1
        assert edited.category_id != category_before  # Coffee Shops now
        assert edited.category_source == "rule"

    async def test_a_new_category_reaches_a_row_that_had_none(
        self,
        async_db_session: AsyncSession,
        account: FinanceAccount,
        edited: FinanceTransaction,
    ) -> None:
        """No category held and one not made yet are both None to the plan:
        they are not the same category."""
        edited.category_id, edited.category_source = None, "unset"
        await async_db_session.flush()

        await _import(async_db_session, account, _qif_edited())

        assert edited.category_id is not None
        assert edited.category_source == "rule"

    @pytest.mark.usefixtures("imported")
    async def test_preview_counts_match_commit_and_write_nothing(
        self, async_db_session: AsyncSession, account: FinanceAccount
    ) -> None:
        data = _qif_edited(extra_row=True)
        tables = (
            FinanceImportBatch,
            FinanceTransaction,
            FinanceCategory,
            FinanceAccount,
        )

        async def _row_counts() -> list[int]:
            return [len(await rows_of(async_db_session, table)) for table in tables]

        before = await _row_counts()
        plan = await _preview(async_db_session, account, data)
        assert await _row_counts() == before  # a preview is a pure read
        assert plan.new_category_hints == ["Coffee Shops"]

        result = await _import(async_db_session, account, data)
        assert (result.rows_inserted, result.rows_updated) == (1, 1)
        for outcome in ("inserted", "updated", "duplicate", "skipped", "error"):
            assert plan.count(outcome) == getattr(result, f"rows_{outcome}")

    async def test_preview_of_identical_file_short_circuits(
        self,
        async_db_session: AsyncSession,
        account: FinanceAccount,
        imported: int | None,
    ) -> None:
        plan = await _preview(async_db_session, account, _qif())

        assert plan.identical_batch_id == imported
        assert plan.rows == []
        assert plan.rows_total == 8


async def test_planning_does_not_load_deleted_transactions(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    await seed_account(svc, name="TOTAL CHECKING")
    rows = [
        _row(name="Coffee", account_key="TOTAL CHECKING"),
        _row(name="Lunch", amount=-1200, account_key="TOTAL CHECKING"),
    ]
    await _ingest(async_db_session, rows, None)
    ids = [txn.id for txn in await _ledger(svc)]
    assert len(ids) == 2
    await svc.soft_delete_transactions(ids, owner_user_id=1)
    async_db_session.expunge_all()
    loaded: list[FinanceTransaction] = []

    def track_load(_session: Session, instance: object) -> None:
        if isinstance(instance, FinanceTransaction) and instance.deleted_at is not None:
            loaded.append(instance)

    session = async_db_session.sync_session
    event.listen(session, "loaded_as_persistent", track_load)
    try:
        plan = await imports.plan_transactions(
            async_db_session,
            owner_user_id=1,
            parsed=rows[:1],
            auto_create_accounts=True,
        )
    finally:
        event.remove(session, "loaded_as_persistent", track_load)

    assert [row.status for row in plan.rows] == ["skipped"]
    assert "deleted" in (plan.rows[0].reason or "")
    assert not loaded


class TestWhatWasDeletedStaysDeleted:
    """Deleting is a standing decision: a later import of the same rows must
    not bring them back. Both dedup lanes are partial indexes on ``deleted_at
    IS NULL``, so without a guard the exact same row re-inserts as "new". What
    is held back is ignored - visibly counted, never written."""

    @staticmethod
    def _rows(second_account: str) -> list[ParsedTransaction]:
        return [
            _row(name="Coffee", account_key="TOTAL CHECKING"),
            _row(name="Car payment", amount=-70_000, account_key=second_account),
        ]

    async def test_a_deleted_row_replans_as_ignored(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        await seed_account(svc, name="TOTAL CHECKING")
        first = await _ingest(async_db_session, self._rows("TOTAL CHECKING"), None)
        assert first.rows_inserted == 2
        coffee = next(r for r in await _ledger(svc) if r.name == "Coffee")
        await svc.soft_delete_transactions([coffee.id], owner_user_id=1)

        plan = await imports.plan_transactions(
            async_db_session,
            owner_user_id=1,
            parsed=self._rows("TOTAL CHECKING"),
            auto_create_accounts=True,
        )
        (reason,) = [r.reason for r in plan.rows if r.status == "skipped"]
        assert "deleted" in (reason or "")
        assert plan.count("duplicate") == 1  # the untouched row still dedups
        assert plan.count("inserted") == 0

        # And the commit executes the same verdict: nothing comes back.
        result = await _ingest(async_db_session, self._rows("TOTAL CHECKING"), None)
        assert (result.rows_inserted, result.rows_ignored) == (0, 1)
        assert [r.name for r in await _ledger(svc)] == ["Car payment"]

    async def test_rows_for_a_removed_account_are_ignored(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        await seed_account(svc, name="TOTAL CHECKING")
        audi = await seed_account(svc, "X017 AUDI A6", "loan", "liability")
        await svc.soft_delete_account(audi.id, owner_user_id=1)

        plan = await imports.plan_transactions(
            async_db_session,
            owner_user_id=1,
            parsed=self._rows("X017 AUDI A6"),
            auto_create_accounts=True,
        )
        # The removed account is neither resurrected nor re-minted...
        assert "X017 AUDI A6" not in plan.new_accounts
        assert plan.removed_accounts == ["X017 AUDI A6"]
        assert plan.count("inserted") == 1
        (ignored,) = [r for r in plan.rows if r.status == "skipped"]
        assert ignored.account_key == "X017 AUDI A6"
        assert "removed" in (ignored.reason or "")
        shown = await _preview_payload(async_db_session, plan)
        assert (shown.rows_skipped, shown.rows_ignored) == (0, 1)

        # ...and ingest executes the same verdict.
        result = await _ingest(async_db_session, self._rows("X017 AUDI A6"), None)
        assert (result.rows_inserted, result.rows_ignored) == (1, 1)
        accounts, _ = await svc.list_accounts(owner_user_id=1)
        assert [a.name for a in accounts] == ["TOTAL CHECKING"]


@pytest.mark.parametrize(
    # Each binds the parser at import time in its own module.
    ("module", "entry"),
    [(preview, _preview), (imports, _import)],
)
async def test_a_file_is_parsed_off_the_event_loop(
    module: Any,
    entry: Callable[..., Awaitable[Any]],
    async_db_session: AsyncSession,
    account: FinanceAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parsing up to 10 MB of text is the import's one big sync CPU chunk.

    On the loop it starves everything sharing the process - health polls
    time out and the job's own SSE stream drops - so both entry points
    must hand the parse to a worker thread.
    """
    seen: list[threading.Thread] = []

    def fake_parse(file_name: str | None, file_bytes: bytes) -> tuple[str, list[Any]]:
        seen.append(threading.current_thread())
        return "qfx", []

    monkeypatch.setattr(module, "_parse_by_extension", fake_parse)

    await entry(async_db_session, account, b"x", "a.qfx")

    assert seen and seen[0] is not threading.main_thread()


async def test_any_number_of_edited_transactions_is_read(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    """More ids than a statement takes, with a row among the first, the middle
    and the last of them."""
    account = await seed_account(svc)
    stored = {1, 20_000, 40_000}
    async_db_session.add_all(
        FinanceTransaction(
            id=txn_id,
            owner_user_id=1,
            account_id=account.id,
            source="manual",
            amount=-100,
            date_=date(2026, 1, 1),
        )
        for txn_id in stored
    )
    await async_db_session.flush()

    with statements("SELECT") as selects:
        found = await transactions_by_id(async_db_session, set(range(1, 40_001)))

    assert set(found) == stored
    # SQLite's own default: some builds of it take more and would not complain.
    assert max(sql.count("?") for sql in selects) <= 32_766
