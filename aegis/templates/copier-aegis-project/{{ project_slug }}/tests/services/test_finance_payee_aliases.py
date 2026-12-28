"""Tests for a payee name that OUTLIVES the transactions it was given to.

Naming a payee used to be a one-time stamp: ``assign_merchant`` set
``merchant_id`` on the rows in front of you and nothing recorded what the
bank descriptor meant. The next import arrived payee-less and offered the
same groups for naming again - on the real ledger, ShopRite among them,
already named months earlier.

The category axis has had this since the beginning
(``FinanceCategoryAlias``: free text -> canonical category, written on
create, read at import). These cover the merchant axis catching up.

An alias keys on ``transaction_payee_key`` - the same four-token
grouping the user was shown when they named it. Keying on the whole
descriptor was tried first and measured against the real ledger, where
it is close to useless: ShopRite's 407 transactions carry 211 distinct
descriptors (the card tail and date are baked into each) and only 8
prefixes, so half of next month's rows would arrive as text nobody had
ever seen.

The prefix is a heuristic, and these pin down what that costs. 5 of the
ledger's 240 named prefixes mean more than one payee - "NON CHASE ATM
WITHDRAW" covers four - so a key taught a second payee is treated as a
conflict rather than a correction, and stops resolving unattended.
"""

from datetime import date
from typing import ClassVar

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.adapters.importers import imports
from app.services.finance.adapters.importers.base import ParsedTransaction
from app.services.finance.models import (
    FinanceAccount,
    FinanceMerchant,
    FinanceMerchantAlias,
    FinanceTransaction,
)
from app.services.finance.service import FinanceService
from app.services.finance.utils import normalize_payee, transaction_payee_key
from tests._services import Reruns
from tests._session import statements
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_payee_txn as _txn

# The descriptor from the live ledger that raised this: a ShopRite the
# review reported as an unnamed, uncategorized payee.
SHOPRITE = "SHPRTE NTH RD&WNSW GT XXX-XXX-6086 NY"
# Same store, different card and day - the variance the four-token prefix
# exists to absorb.
SHOPRITE_AGAIN = "SHPRTE NTH RD&WNSW GT POUGHKEEPSIE NYXX8683 07/22"


KEY = "SHPRTE NTH RD WNSW"  # what both descriptors above group under


async def _stored(session: AsyncSession) -> list[FinanceMerchantAlias]:
    """Every alias row, in ONE read. A test that asks both questions asks
    them of this list rather than running the select twice - which is
    both a waste and the exact shape the N+1 gate watches for."""
    return list((await session.exec(select(FinanceMerchantAlias))).all())


def _by_key(rows: list[FinanceMerchantAlias]) -> dict[str, int]:
    return {row.normalized_alias: row.merchant_id for row in rows}


def _flagged(rows: list[FinanceMerchantAlias]) -> set[str]:
    return {row.normalized_alias for row in rows if row.is_ambiguous}


async def _aliases(session: AsyncSession) -> dict[str, int]:
    return _by_key(await _stored(session))


@pytest.fixture
async def account(svc: FinanceService) -> FinanceAccount:
    return await _account(svc)


@pytest.fixture
async def shoprite(svc: FinanceService) -> FinanceMerchant:
    return await svc.create_merchant("ShopRite", owner_user_id=1)


@pytest.fixture
async def seen(svc: FinanceService, account: FinanceAccount) -> FinanceTransaction:
    """A swipe at the store, not named yet."""
    return await _txn(svc, account.id, SHOPRITE, date(2026, 6, 28), -8_412)


@pytest.fixture
async def named(
    svc: FinanceService, seen: FinanceTransaction, shoprite: FinanceMerchant
) -> FinanceMerchant:
    """The payee that swipe was given to."""
    await svc.assign_merchant([seen.id], shoprite.id, owner_user_id=1)
    return shoprite


class TestTheKeyAnAliasIsStoredUnder:
    def test_a_swipes_card_tail_and_date_fall_outside_the_key(self) -> None:
        """Why the whole descriptor cannot be the memory: these two are
        the same store on different days, and share only the prefix."""
        assert transaction_payee_key(None, SHOPRITE, None) == KEY
        assert transaction_payee_key(None, SHOPRITE_AGAIN, None) == KEY

    def test_the_merchant_name_wins_over_the_raw_descriptor(self) -> None:
        assert transaction_payee_key("ShopRite", SHOPRITE, "x") == "SHOPRITE"
        assert transaction_payee_key(None, None, "x") == "X"


class TestNamingRecordsWhatItMeant:
    async def test_a_named_group_is_remembered_under_one_key(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
        seen: FinanceTransaction,
        shoprite: FinanceMerchant,
    ) -> None:
        """Naming a GROUP is one decision, and it is remembered as one
        key - the same key the group was presented under, which is what
        a later row will arrive matching."""
        again = await _txn(svc, account.id, SHOPRITE_AGAIN, date(2026, 7, 22), -3_305)

        await svc.assign_merchant([seen.id, again.id], shoprite.id, owner_user_id=1)

        stored = await _stored(async_db_session)
        assert _by_key(stored) == {KEY: shoprite.id}
        assert _flagged(stored) == set()

    async def test_clearing_a_payee_records_nothing(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        seen: FinanceTransaction,
    ) -> None:
        """``merchant_id=None`` is an erasure, and an erasure has no name
        to teach."""
        await svc.assign_merchant([seen.id], None, owner_user_id=1)

        assert await _aliases(async_db_session) == {}

    # Naming the second one again settles nothing: the key still means both.
    @pytest.mark.parametrize(
        "payees", [["Shell"], ["Shell", "Exxon"], ["Shell", "Shell"]]
    )
    async def test_another_payee_for_one_key_keeps_the_newest_and_flags_it(
        self,
        payees: list[str],
        svc: FinanceService,
        async_db_session: AsyncSession,
        seen: FinanceTransaction,
        named: FinanceMerchant,
    ) -> None:
        """The newest answer is kept - the user just gave it - but the key
        is no longer trusted unattended, because being taught two payees
        is what a genuinely ambiguous descriptor looks like. Better to ask
        than to file every withdrawal under whoever was named last."""
        for name in payees:
            newest = await svc.create_merchant(name, owner_user_id=1)
            await svc.assign_merchant([seen.id], newest.id, owner_user_id=1)

        stored = await _stored(async_db_session)
        assert _by_key(stored) == {KEY: newest.id}
        assert _flagged(stored) == {KEY}
        assert await svc.resolve_merchant_aliases([SHOPRITE], owner_user_id=1) == {}

    async def test_renaming_to_the_same_payee_is_not_a_conflict(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        seen: FinanceTransaction,
        named: FinanceMerchant,
    ) -> None:
        """Re-confirming a payee must not poison its own key."""
        await svc.assign_merchant([seen.id], named.id, owner_user_id=1)

        assert _flagged(await _stored(async_db_session)) == set()

    async def test_a_payee_group_assign_records_its_descriptors_too(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        seen: FinanceTransaction,
        shoprite: FinanceMerchant,
    ) -> None:
        """``assign_payee_group`` resolves ids server-side from the keys
        and hands them to ``assign_merchant``, so it inherits the memory
        rather than needing its own."""
        assert await svc.assign_payee_group([KEY], shoprite.id, owner_user_id=1) == 1

        assert await _aliases(async_db_session) == {KEY: shoprite.id}


class TestResolvingADescriptor:
    async def test_a_known_store_resolves_to_its_payee(
        self, svc: FinanceService, named: FinanceMerchant
    ) -> None:
        """A different card and day too, which is the case that raised the
        ticket. One nobody named is absent rather than None."""
        asked = [SHOPRITE, SHOPRITE_AGAIN, "WHO KNOWS", "", None]

        resolved = await svc.resolve_merchant_aliases(asked, owner_user_id=1)

        assert resolved == {SHOPRITE: named.id, SHOPRITE_AGAIN: named.id}

    async def test_another_owners_alias_is_not_borrowed(
        self, svc: FinanceService, named: FinanceMerchant
    ) -> None:
        assert await svc.resolve_merchant_aliases([SHOPRITE], owner_user_id=2) == {}


def _qif(payee: str) -> bytes:
    return (f"!Type:Bank\nD08/15/2026\nT-52.18\nP{payee}\nLGroceries\n^\n").encode()


class TestTheNextImportAlreadyKnows:
    @pytest.mark.parametrize("known", [True, False])
    async def test_a_row_arrives_with_the_payee_its_descriptor_was_given(
        self,
        known: bool,
        svc: FinanceService,
        account: FinanceAccount,
        named: FinanceMerchant,
    ) -> None:
        """The whole point: name it once, and the row that lands next month
        is already filed. No guessing: an unrecognized descriptor goes to
        the naming backlog."""
        result = await svc.import_file(
            owner_user_id=1,
            file_name="next-month.qif",
            file_bytes=_qif(SHOPRITE if known else "SOME PLACE NOBODY NAMED"),
            account_id=account.id,
        )

        assert result.rows_inserted == 1
        txns, _total = await svc.list_transactions(owner_user_id=1)
        (arrived,) = [t for t in txns if t.date_ == date(2026, 8, 15)]
        assert arrived.merchant_id == (named.id if known else None)


# --- shapes taken verbatim from the live ledger -----------------------------
#
# The rules above are easy to get right on invented strings. These are the
# descriptors that actually exist, with the payees actually attached to
# them, so a later change to normalize_payee or transaction_payee_key has
# to face the data rather than the examples that suited the design.

# One store, 226 rows, a different card tail and date on every swipe.
SHOPRITE_INSTORE = [
    "SHPRTE NTH RD&WNSW GT XXX-XXX-6086 NY 06/28",
    "SHPRTE NTH RD&WNSW GT POUGHKEEPSIE NYXX8683 07/22",
    "SHPRTE NTH RD&WNSW GT XXX-XXX-4474 NY 08/03",
]
# The same store through Apple Pay - a DIFFERENT key, and correctly so.
SHOPRITE_APPLE_PAY = "AplPay SHOPRITE POUGPOUGHKEEPSI"

# One prefix, four real payees: the ledger's worst case.
ATM_HUDSON_VALLEY = "NON-CHASE ATM WITHDRAW XX4474 07/0125 OLD VI"
ATM_CHASE = "NON-CHASE ATM WITHDRAW XX1593 01/1425 OLD VI"


class TestTheShapesTheLedgerActuallyHas:
    def test_every_in_store_swipe_of_one_shoprite_is_one_key(self) -> None:
        """226 rows on the real ledger, no two descriptors identical. This
        is why the whole descriptor cannot be the memory."""
        keys = {transaction_payee_key(None, d, None) for d in SHOPRITE_INSTORE}
        assert keys == {KEY}
        assert len({normalize_payee(d) for d in SHOPRITE_INSTORE}) == 3

    def test_apple_pay_is_a_separate_key_from_the_same_store(self) -> None:
        """Naming the in-store rows must NOT silently claim the wallet
        rows: the prefix groups what a person confirmed, and nobody
        confirmed these together."""
        assert transaction_payee_key(None, SHOPRITE_APPLE_PAY, None) != KEY

    async def test_naming_one_swipe_covers_the_rest_of_that_store(
        self, svc: FinanceService, named: FinanceMerchant
    ) -> None:
        resolved = await svc.resolve_merchant_aliases(
            [*SHOPRITE_INSTORE, SHOPRITE_APPLE_PAY], owner_user_id=1
        )

        assert resolved == {d: named.id for d in SHOPRITE_INSTORE}

    @pytest.mark.parametrize(
        ("first", "second", "key"),
        [
            # On the real ledger this one prefix covers Hudson Valley Grounded
            # (59 rows), Chase - Non Atm Withdraw (152), Chase (3) and Fenix
            # Barbershop (1). Whichever was named last would otherwise claim
            # every future withdrawal.
            (ATM_HUDSON_VALLEY, ATM_CHASE, "NON CHASE ATM WITHDRAW"),
            # 23 rows of DoorDash and 1 of Wing Stop. The descriptor is
            # identical, so no key could separate them.
            ("Doordash", "Doordash", "DOORDASH"),
        ],
    )
    async def test_a_key_shown_to_mean_two_payees_stops_guessing(
        self,
        first: str,
        second: str,
        key: str,
        svc: FinanceService,
        async_db_session: AsyncSession,
        account: FinanceAccount,
    ) -> None:
        for day, descriptor in enumerate((first, second), start=1):
            txn = await _txn(svc, account.id, descriptor, date(2026, 7, day), -20_000)
            payee = await svc.create_merchant(f"Payee {day}", owner_user_id=1)
            await svc.assign_merchant([txn.id], payee.id, owner_user_id=1)

        assert _flagged(await _stored(async_db_session)) == {key}
        asked = [first, second]
        assert await svc.resolve_merchant_aliases(asked, owner_user_id=1) == {}


class TestTheImportAsksOnce:
    async def test_payee_resolution_does_not_grow_with_the_row_count(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Descriptors barely repeat within a file - the card tail and
        date vary per swipe - so the per-descriptor cache that works for
        categories would miss on nearly every row here. Caught for real
        while building this: the first version resolved per row and
        tripped the ingest query-count guard.
        """

        async def _ingest(label: str, n: int) -> int:
            account = await _account(svc, name=f"Acct {label}")
            parsed = [
                ParsedTransaction(
                    date=date(2026, 1, 1),
                    amount=-100 - i,
                    source="ofx",
                    external_id=f"{label}-{i}",
                    external_id_source="fitid",
                    # Every descriptor distinct, as real swipes are.
                    name=f"SHPRTE NTH RD&WNSW GT XXX-XXX-{i:04d} NY",
                )
                for i in range(n)
            ]
            with statements("SELECT") as selects:
                await imports.ingest_transactions(
                    async_db_session,
                    owner_user_id=1,
                    source_type="ofx",
                    file_name=f"{label}.ofx",
                    file_bytes=label.encode(),
                    parsed=parsed,
                    default_account_id=account.id,
                )
            return len(selects)

        small = await _ingest("small", 5)
        large = await _ingest("large", 50)

        # Ten times the rows, at most one more read. The payee lookup is one
        # query for the whole file, like the dedup preload beside it.
        assert 0 < small
        assert large <= small + 1, f"{small} selects for 5 rows, {large} for 50"


class TestRebuildingTheMemoryFromWhatIsAlreadyNamed(Reruns):
    """The table ships empty, so the 11,189 payees already named on the
    live ledger would teach it nothing - including the ShopRite that
    raised the ticket. This rebuilds it from the namings that already
    exist.

    Not a one-off. ``finance restore`` loads archives written before this
    table existed, and every alias is DERIVED from
    ``transaction_payee_key``, so a change to that key leaves every
    stored row stale with nothing to notice. It sits beside
    ``recompute-snapshots``, which is the same animal.
    """

    writes = (FinanceMerchantAlias,)
    # It writes the table anew, so its rows are new ones that say the same.
    touches: ClassVar[set[str]] = {"id", "created_at", "updated_at"}

    @staticmethod
    async def _named_before(db: AsyncSession, **payees: list[str]) -> dict[str, int]:
        """Rows named the way the ledger was BEFORE aliases existed: the
        payee is set, nothing records what the descriptor meant."""
        svc = FinanceService(db)
        account = await _account(svc)
        ids = {}
        for name, descriptors in payees.items():
            ids[name] = (await svc.create_merchant(name, owner_user_id=1)).id
            for day, descriptor in enumerate(descriptors, start=1):
                txn = await _txn(
                    svc, account.id, descriptor, date(2026, 6, day), -8_412
                )
                txn.merchant_id = ids[name]
                db.add(txn)
        await db.flush()
        return ids

    async def given(self, db: AsyncSession) -> None:
        await self._named_before(db, shoprite=SHOPRITE_INSTORE)

    async def run(self, db: AsyncSession) -> None:
        await FinanceService(db).recompute_payee_aliases(owner_user_id=1)

    async def test_it_learns_one_key_per_named_group(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        ids = await self._named_before(async_db_session, shoprite=SHOPRITE_INSTORE)

        counts = await svc.recompute_payee_aliases(owner_user_id=1)

        assert await _aliases(async_db_session) == {KEY: ids["shoprite"]}
        assert counts == {"transactions": 3, "keys": 1, "ambiguous": 0}

    async def test_a_key_two_payees_share_is_flagged_from_the_history(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """The conflict is already sitting in the data, so the rebuild has
        to see it there rather than waiting to be taught twice."""
        await self._named_before(
            async_db_session, hudson=[ATM_HUDSON_VALLEY], chase=[ATM_CHASE]
        )

        counts = await svc.recompute_payee_aliases(owner_user_id=1)

        assert counts["ambiguous"] == 1
        flagged = _flagged(await _stored(async_db_session))
        assert flagged == {"NON CHASE ATM WITHDRAW"}
        assert await svc.resolve_merchant_aliases([ATM_CHASE], owner_user_id=1) == {}

    async def test_it_drops_a_key_the_data_no_longer_supports(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        seen: FinanceTransaction,
        named: FinanceMerchant,
    ) -> None:
        """A recompute answers to the transactions, not to what it wrote
        last time - otherwise clearing a payee would leave the ledger
        still quietly believing the old answer. A row with no payee
        teaches nothing."""
        await svc.assign_merchant([seen.id], None, owner_user_id=1)

        counts = await svc.recompute_payee_aliases(owner_user_id=1)

        assert counts == {"transactions": 0, "keys": 0, "ambiguous": 0}
        assert await _aliases(async_db_session) == {}
