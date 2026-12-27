"""Whose money a row describes.

The ledger has always recorded whose APP a row lives in, never whose
money it is. Households manage money for other people - a parent's
checking account, a child's savings, a trust - and with one owner column
those sit beside the household's own, indistinguishable, so every total
silently mixes two people's money and "what were his resources on this
date" is not a question anyone can ask.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import FinanceAccount, FinanceSubject
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_stream


class TestListedSubjects(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceSubject:
        return await FinanceService(db).create_subject(
            name="Dad", kind="person", owner_user_id=place
        )

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        subjects = await FinanceService(db).list_subjects(owner_user_id=place)
        return [subject.id for subject in subjects]


class TestSubjects:
    @pytest.fixture
    async def dad(self, svc: FinanceService) -> FinanceSubject:
        return await svc.create_subject(name="Dad", owner_user_id=1)

    @pytest.fixture
    async def theirs(self, svc: FinanceService, dad: FinanceSubject) -> FinanceAccount:
        account = await _account(svc, name="HVCU Checking")
        updated = await svc.assign_subject(account.id, dad.id, owner_user_id=1)
        assert updated is not None and updated.subject_id == dad.id
        return account

    async def test_accounts_can_be_narrowed_to_whose_they_are(
        self, svc: FinanceService, dad: FinanceSubject, theirs: FinanceAccount
    ) -> None:
        """Null is not "unknown", it is "ours" - so nothing about an existing
        ledger changes when subjects arrive."""
        ours = await _account(svc, name="Household Checking")
        assert ours.subject_id is None

        for subject_id, shown in (
            (dad.id, {theirs.id}),
            (0, {ours.id}),
            (None, {ours.id, theirs.id}),
        ):
            rows, _total = await svc.list_accounts(
                owner_user_id=1, subject_id=subject_id
            )
            assert {account.id for account in rows} == shown

    async def test_a_subject_can_be_released(
        self, svc: FinanceService, theirs: FinanceAccount
    ) -> None:
        updated = await svc.assign_subject(theirs.id, None, owner_user_id=1)

        assert updated is not None and updated.subject_id is None

    async def test_a_stream_carries_the_subject_too(
        self, svc: FinanceService, dad: FinanceSubject
    ) -> None:
        """Resources and income both answer "whose", or the question is
        only half answerable."""
        stream = await seed_stream(
            svc,
            name="NYSLRS",
            direction="inflow",
            expected_amount=100_493,
            next_expected_date=date(2026, 9, 30),
            subject_id=dad.id,
        )

        assert stream.subject_id == dad.id

    async def test_an_unknown_kind_is_refused_before_the_database_sees_it(
        self, svc: FinanceService
    ) -> None:
        """The check constraint would catch it, but as an IntegrityError at
        flush - a caller deserves to be told which values exist."""
        with pytest.raises(ValueError, match="kind"):
            await svc.create_subject(name="Dad", kind="pet", owner_user_id=1)
