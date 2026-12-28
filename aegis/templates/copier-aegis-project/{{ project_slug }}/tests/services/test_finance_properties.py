"""Property metadata: the Pydantic contract stored on a property account.

Real estate is an account (``account_type='property'``) wearing metadata,
the same shape goals and envelopes use - no new tables. The model IS the
validation boundary: a bad figure must fail on the way in, not sit in JSON
where every later reader has to re-guess it.
"""

from datetime import date
from typing import Any

from pydantic import ValidationError
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.ledger.properties import (
    PROPERTY_ACCOUNT_TYPE,
    property_metadata,
    secured_position,
    set_property_metadata,
)
from app.services.finance.models import FinanceAccount
from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account

FACTS: dict[str, Any] = {
    "purchase_price": 28_500_000,
    "purchase_date": date(2016, 8, 1),
    "down_payment": 5_700_000,
    "property_kind": "rental",
    "valuation_source": "appraisal",
    "valuation_as_of": date(2026, 8, 1),
    "address_label": "The house",
    "ownership_share_bps": 5_000,
    "include_in_net_worth": False,
}


@pytest.fixture
async def house(svc: FinanceService) -> FinanceAccount:
    return await seed_account(svc, "The house", PROPERTY_ACCOUNT_TYPE)


@pytest.fixture
async def mortgage(svc: FinanceService) -> FinanceAccount:
    return await seed_account(svc, "Mortgage", "loan", "liability")


class TestTheStoredFacts:
    def test_they_read_back_as_written_and_neighbours_survive(self) -> None:
        stored = set_property_metadata({"unrelated": 1}, **FACTS)

        assert all(key.startswith("property_") for key in stored if key != "unrelated")
        meta = property_metadata(stored)
        assert meta is not None
        assert {name: getattr(meta, name) for name in FACTS} == FACTS
        assert stored["unrelated"] == 1

    def test_defaults_are_conservative(self) -> None:
        meta = property_metadata(set_property_metadata(None, purchase_price=1))

        assert meta is not None
        assert meta.include_in_net_worth is True
        assert meta.ownership_share_bps == 10_000  # wholly owned
        assert meta.valuation_source == "user"
        assert meta.property_kind == "primary"

    def test_the_kind_key_is_the_presence_marker(self) -> None:
        """Purchase price is optional - a house you inherited has none -
        so presence cannot hang on it."""
        assert property_metadata({"property_kind": "primary"}) is not None
        for blob in ({}, None, {"goal_target_amount": 5}):
            assert property_metadata(blob) is None

    @pytest.mark.parametrize(
        "facts",
        [
            {"purchase_price": 0, "down_payment": 0},
            {"purchase_price": 100, "down_payment": 100},
            {"ownership_share_bps": 1},
        ],
        ids=["given", "paid in full", "a sliver"],
    )
    def test_the_least_and_the_most_there_can_be(self, facts: dict[str, int]) -> None:
        meta = property_metadata(set_property_metadata(None, **facts))

        assert {name: getattr(meta, name) for name in facts} == facts

    @pytest.mark.parametrize(
        ("bad", "why"),
        [
            ({"purchase_price": -1}, "cannot be negative, got -1"),
            ({"down_payment": -1}, "cannot be negative, got -1"),
            ({"valuation_source": "vibes"}, "vibes"),
            ({"property_kind": "spaceship"}, "spaceship"),
            ({"ownership_share_bps": 10_001}, "between 1 and 10000 bps"),
            ({"ownership_share_bps": 0}, "between 1 and 10000 bps"),
            # A data-entry slip that would silently distort every equity
            # figure derived from it.
            (
                {"purchase_price": 100, "down_payment": 101},
                "exceeds the purchase price",
            ),
        ],
    )
    def test_a_bad_figure_is_refused(self, bad: dict[str, Any], why: str) -> None:
        with pytest.raises(ValueError, match=why):
            set_property_metadata(None, **bad)

    def test_corrupt_stored_source_fails_loudly_on_read(self) -> None:
        with pytest.raises(ValueError, match="vibes"):
            property_metadata(
                {"property_kind": "primary", "property_valuation_source": "vibes"}
            )

    def test_a_parsed_meta_cannot_be_mutated(self) -> None:
        meta = property_metadata(set_property_metadata(None, **FACTS))
        assert meta is not None

        with pytest.raises(ValidationError, match="frozen"):
            meta.purchase_price = 1  # type: ignore[misc]


class TestServiceWrite:
    """Writing property facts through the service, on a real account row."""

    async def test_an_unsent_field_keeps_its_stored_value(
        self, svc: FinanceService, house: FinanceAccount
    ) -> None:
        """The dialog shows six of the nine fields. A write that sent defaults
        for the other three would silently reset them - an address label typed
        once would vanish the next time anything else was saved."""
        await svc.set_property_details(house.id, owner_user_id=1, **FACTS)

        await svc.set_property_details(house.id, owner_user_id=1, down_payment=1)
        updated = await svc.set_property_details(
            house.id, owner_user_id=1, include_in_net_worth=True
        )

        assert updated is not None
        meta = property_metadata(updated.metadata_)
        assert meta is not None
        assert {name: getattr(meta, name) for name in FACTS} == {
            **FACTS,
            "down_payment": 1,
            "include_in_net_worth": True,
        }

    async def test_false_is_a_value_not_an_omission(
        self, svc: FinanceService, house: FinanceAccount
    ) -> None:
        await svc.set_property_details(house.id, owner_user_id=1)

        await svc.set_property_details(
            house.id, owner_user_id=1, include_in_net_worth=False
        )

        meta = property_metadata(house.metadata_)
        assert meta is not None
        assert meta.include_in_net_worth is False

    async def test_a_bad_figure_never_reaches_the_row(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        house: FinanceAccount,
    ) -> None:
        with pytest.raises(ValueError, match="vibes"):
            await svc.set_property_details(
                house.id, owner_user_id=1, valuation_source="vibes"
            )

        await async_db_session.refresh(house)
        assert property_metadata(house.metadata_) is None


@pytest.mark.parametrize(
    ("value", "liens", "position"),
    [
        (71_120_000, [18_700_000], (52_420_000, 2629)),  # 26.29%
        # A second lien stacks into both figures.
        (71_120_000, [18_700_000, 3_000_000], (49_420_000, 3051)),
        # A worthless property has no ratio.
        (0, [18_700_000], (-18_700_000, None)),
        # Removing the link removes the derived numbers entirely, it does not
        # leave 100%-equity noise.
        (71_120_000, [], None),
    ],
)
def test_equity_and_ltv_derive_from_the_linked_balances(
    value: int, liens: list[int], position: tuple[int, int | None] | None
) -> None:
    derived = secured_position(value, liens)

    assert (derived and (derived.equity, derived.ltv_bps)) == position


class TestSecuredDebtService:
    """The write path stores only what the user confirms (lien priority is
    never inferred), and refuses links that cannot mean anything (a checking
    account "securing" a loan, a lien on an asset that is not a property)."""

    async def test_link_then_unlink_round_trips(
        self, svc: FinanceService, house: FinanceAccount, mortgage: FinanceAccount
    ) -> None:
        detail = await svc.set_secured_debt(
            mortgage.id,
            owner_user_id=1,
            secured_by_account_id=house.id,
            lien_position=1,
        )
        assert detail.account_id == mortgage.id
        assert (detail.secured_by_account_id, detail.lien_position) == (house.id, 1)
        linked_at = detail.updated_at

        detail = await svc.set_secured_debt(
            mortgage.id, owner_user_id=1, secured_by_account_id=None
        )

        assert (detail.secured_by_account_id, detail.lien_position) == (None, None)
        # The row must LOOK changed: sync reconciliation and audit reads
        # trust updated_at, and a silent write hides the unlink from both.
        assert detail.updated_at > linked_at

    @pytest.mark.parametrize(("said", "kept"), [(None, 1), (2, 2)])
    async def test_liens_count_from_the_first(
        self,
        said: int | None,
        kept: int,
        svc: FinanceService,
        house: FinanceAccount,
        mortgage: FinanceAccount,
    ) -> None:
        detail = await svc.set_secured_debt(
            mortgage.id,
            owner_user_id=1,
            secured_by_account_id=house.id,
            lien_position=said,
        )

        assert detail.lien_position == kept

    async def test_only_a_property_secures_and_only_a_liability_is_secured(
        self, svc: FinanceService, house: FinanceAccount, mortgage: FinanceAccount
    ) -> None:
        checking = await seed_account(svc)

        for debt, security, lien in (
            (mortgage, checking, 1),
            (house, house, 1),
            (mortgage, house, 0),
        ):
            with pytest.raises(ValueError):
                await svc.set_secured_debt(
                    debt.id,
                    owner_user_id=1,
                    secured_by_account_id=security.id,
                    lien_position=lien,
                )
