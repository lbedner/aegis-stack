"""What the finance tables keep, and what they refuse.

Runs on the in-memory SQLite session from conftest, which enforces foreign
keys, so a broken key, a second of what there may be one of, and a value
outside its set are refused here as they would be on Postgres. A refusal is
held to the constraint that made it: any other would pass for it.
"""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.services.finance.models import (
    FinanceAccount,
    FinanceAttachment,
    FinanceBalanceSnapshot,
    FinanceBudget,
    FinanceBudgetCategory,
    FinanceCategory,
    FinanceCategoryAlias,
    FinanceConnection,
    FinanceCurrency,
    FinanceFxRate,
    FinanceHolding,
    FinanceImportBatch,
    FinanceImportBatchRow,
    FinanceImportProfile,
    FinanceInsight,
    FinanceInstitution,
    FinanceLiabilityDetail,
    FinanceMerchant,
    FinanceNetWorthSnapshot,
    FinanceRecurringStream,
    FinanceRule,
    FinanceSecurity,
    FinanceSecurityPrice,
    FinanceSpendingBaseline,
    FinanceTag,
    FinanceTrade,
    FinanceTransaction,
    FinanceTransactionChangelog,
    FinanceTransactionSplit,
    FinanceTransactionTag,
    FinanceTransfer,
    FinanceValuation,
    FinanceWebhookEvent,
)
from tests._session import rows_of

Fields = dict[str, Any]
Put = Callable[..., Awaitable[Any]]

DAY = date(2026, 7, 4)

# The least of each that saves. A model for a value is a row this one points
# at: one of it is made, and its id goes in.
LEAST: dict[Any, Fields] = {
    FinanceCurrency: {"code": "jpy", "name": "Yen"},
    FinanceFxRate: {
        "base_currency": "usd",
        "quote_currency": "eur",
        "rate_date": DAY,
        "rate_e8": 92_000_000,
    },
    FinanceInstitution: {"provider": "plaid", "name": "Chase"},
    FinanceConnection: {"provider": "plaid", "connection_type": "oauth_access_token"},
    FinanceWebhookEvent: {"provider": "plaid"},
    FinanceAccount: {
        "provider": "plaid",
        "name": "Chase Checking",
        "account_type": "checking",
        "classification": "asset",
    },
    FinanceBalanceSnapshot: {
        "account_id": FinanceAccount,
        "balance_date": DAY,
        "balance": 842_650,
    },
    FinanceNetWorthSnapshot: {"owner_user_id": 1, "as_of_date": DAY},
    FinanceValuation: {
        "account_id": FinanceAccount,
        "as_of_date": DAY,
        "value": 50_500_000,
    },
    FinanceLiabilityDetail: {"account_id": FinanceAccount},
    FinanceTransaction: {
        "account_id": FinanceAccount,
        "source": "plaid",
        "amount": -4_599,
        "date_": DAY,
    },
    FinanceTransactionSplit: {
        "parent_transaction_id": FinanceTransaction,
        "amount": -3_000,
    },
    FinanceTransfer: {"match_method": "user_manual"},
    FinanceCategory: {"slug": "gifts", "name": "Gifts", "classification": "expense"},
    FinanceCategoryAlias: {
        "category_id": FinanceCategory,
        "alias_text": "DINING",
        "normalized_alias": "dining",
    },
    FinanceMerchant: {"name": "Hulu", "normalized_name": "hulu", "source": "plaid"},
    FinanceTag: {"owner_user_id": 1, "name": "Work", "normalized_name": "work"},
    FinanceTransactionTag: {
        "transaction_id": FinanceTransaction,
        "tag_id": FinanceTag,
    },
    FinanceRule: {"owner_user_id": 1, "name": "Rename Amazon"},
    FinanceSecurity: {"provider": "plaid"},
    FinanceSecurityPrice: {
        "security_id": FinanceSecurity,
        "price_date": DAY,
        "close_price": 21_450,
        "source": "market_data",
    },
    FinanceHolding: {
        "owner_user_id": 1,
        "account_id": FinanceAccount,
        "security_id": FinanceSecurity,
        "as_of_date": DAY,
        "quantity_e8": 10_00000000,
    },
    FinanceTrade: {
        "owner_user_id": 1,
        "account_id": FinanceAccount,
        "source": "plaid",
        "type": "buy",
        "trade_date": DAY,
    },
    FinanceRecurringStream: {
        "owner_user_id": 1,
        "name": "Netflix",
        "direction": "outflow",
        "frequency": "monthly",
        "source": "plaid",
    },
    FinanceBudget: {
        "owner_user_id": 1,
        "name": "Monthly",
        "period": "monthly",
        "start_date": date(2026, 7, 1),
    },
    FinanceBudgetCategory: {
        "owner_user_id": 1,
        "budget_id": FinanceBudget,
        "period_month": 202607,
        "allocated_amount": 50_000,
    },
    FinanceSpendingBaseline: {
        "owner_user_id": 1,
        "window_months": 6,
        "period_month": 202607,
        "trailing_avg_amount": 42_000,
    },
    FinanceInsight: {
        "owner_user_id": 1,
        "insight_type": "price_hike",
        "severity": "warning",
        "title": "Netflix went up",
        "dedup_key": "price_hike:netflix:202607",
    },
    FinanceImportProfile: {
        "name": "Chase CC",
        "source_format": "csv",
        "amount_sign_convention": "outflow_negative",
    },
    FinanceImportBatch: {"owner_user_id": 1, "source_type": "csv"},
    FinanceImportBatchRow: {
        "import_batch_id": FinanceImportBatch,
        "owner_user_id": 1,
        "row_number": 1,
        "parsed_status": "parsed",
    },
    FinanceAttachment: {
        "owner_user_id": 1,
        "file_name": "receipt.pdf",
        "storage_key": "s3://bucket/receipt.pdf",
    },
    FinanceTransactionChangelog: {
        "transaction_id": FinanceTransaction,
        "owner_user_id": 1,
        "field": "category_id",
        "change_source": "user",
    },
}


@pytest.fixture
async def put(async_db_session: AsyncSession) -> Put:
    """Save the least of a model, changed as said, and what it points at."""
    db, pointed_at = async_db_session, {}

    async def save(model: Any, **fields: Any) -> Any:
        row = LEAST[model] | fields
        for column, value in row.items():
            if isinstance(value, type):
                if value not in pointed_at:
                    pointed_at[value] = (await save(value)).id
                row[column] = pointed_at[value]
        db.add(made := model(**row))
        await db.flush()
        return made

    for code in ("usd", "eur"):
        await save(FinanceCurrency, code=code)
    return save


@pytest.mark.parametrize(
    ("model", "given", "defaults"),
    [
        (FinanceCurrency, {}, {"decimals": 2, "kind": "fiat", "is_active": True}),
        (FinanceFxRate, {}, {"source": "manual"}),
        (
            FinanceInstitution,
            {"supported_products": ["transactions", "balance"]},
            {"oauth_required": False, "uses_tokenized_account_numbers": False},
        ),
        (
            FinanceConnection,
            {"capabilities": {"read_transactions": True}},
            {"status": "healthy", "environment": "sandbox"},
        ),
        (
            FinanceWebhookEvent,
            {"payload": {"item_id": "item_abc"}},
            {"status": "received"},
        ),
        (
            FinanceAccount,
            {},
            {
                "is_on_budget": True,
                "is_manual": False,
                "connection_id": None,
                "currency": "usd",
            },
        ),
        (FinanceValuation, {"source": "zillow"}, {}),
        (
            FinanceLiabilityDetail,
            {"aprs": [{"apr_type": "purchase", "apr_percentage_bps": 1999}]},
            {},
        ),
        (
            FinanceTransaction,
            {
                "location": {"city": "Oakland", "region": "CA"},
                "counterparties": [{"name": "Blue Bottle", "type": "merchant"}],
                "raw_payload": {"transaction_id": "txn_abc"},
                "metadata_": {"note": "morning"},
            },
            {
                "status": "posted",
                "dedup_status": "unique",
                "category_source": "unset",
                "reconciled_status": "uncleared",
                "pending": False,
                "currency": "usd",
            },
        ),
        (
            FinanceTransfer,
            {},
            {"status": "suggested", "is_credit_card_payment": False},
        ),
        (FinanceCategory, {}, {"is_system": False}),
        (FinanceMerchant, {"service_type": "music_streaming"}, {}),
        (
            FinanceRule,
            {
                "conditions": {"payee_contains": "AMZN"},
                "actions": {"set_merchant": "Amazon"},
            },
            {"priority": 100, "is_enabled": True},
        ),
        (FinanceSecurity, {}, {"price_scale": 2, "is_crypto": False}),
        (FinanceTrade, {}, {"price_scale": 2, "pending": False}),
        (
            FinanceRecurringStream,
            {},
            {"status": "early_detection", "is_active": True, "is_subscription": False},
        ),
        (FinanceBudget, {}, {"is_active": True, "rollover": False}),
        (FinanceSpendingBaseline, {}, {}),
        (FinanceInsight, {"data": {"old": 1599, "new": 1899}}, {"status": "new"}),
        (
            FinanceImportProfile,
            {
                "header_signature": ["Transaction Date", "Description", "Amount"],
                "column_mapping": {"Amount": "amount", "Description": "name"},
            },
            {},
        ),
        (FinanceImportBatch, {}, {"status": "pending"}),
        (FinanceImportBatchRow, {"parsed": {"amount": -4_599}}, {}),
        (FinanceTransactionChangelog, {}, {}),
    ],
)
async def test_a_row_is_kept_as_given_with_these_defaults(
    model: Any,
    given: Fields,
    defaults: Fields,
    put: Put,
    async_db_session: AsyncSession,
) -> None:
    made = await put(model, **given)

    (row,) = [row for row in await rows_of(async_db_session, model) if row is made]
    told = {k: v for k, v in LEAST[model].items() if not isinstance(v, type)}
    expected = told | given | defaults
    assert {column: getattr(row, column) for column in expected} == expected


@pytest.mark.parametrize(
    ("model", "wrong", "constraint"),
    [
        (FinanceCurrency, {"kind": "bogus"}, "currency_kind"),
        (FinanceFxRate, {"quote_currency": "usd"}, "fxrate_distinct"),
        (FinanceInstitution, {"provider": "bogus"}, "institution_provider"),
        (FinanceConnection, {"status": "banana"}, "connection_status"),
        (FinanceAccount, {"classification": "banana"}, "account_classification"),
        (FinanceAccount, {"account_type": "spaceship"}, "account_type"),
        (FinanceBalanceSnapshot, {"source": "telepathy"}, "balsnap_source"),
        (FinanceValuation, {"source": "ouija"}, "valuation_source"),
        (FinanceTransaction, {"source": "carrier_pigeon"}, "txn_source"),
        (FinanceTransaction, {"status": "in_the_mail"}, "txn_status"),
        # A row is deduped by its provider's id or by its hash, never both.
        (
            FinanceTransaction,
            {"external_id": "ext_1", "import_hash": "hash_1"},
            "txn_dedup_lane",
        ),
        (
            FinanceTrade,
            {"external_id": "ext_1", "import_hash": "hash_1"},
            "trade_dedup_lane",
        ),
        (FinanceTrade, {"type": "hodl"}, "trade_type"),
        (FinanceTransfer, {"match_method": "vibes"}, "transfer_method"),
        (
            FinanceTransfer,
            {
                "from_transaction_id": FinanceTransaction,
                "to_transaction_id": FinanceTransaction,
            },
            "transfer_distinct",
        ),
        (FinanceCategory, {"classification": "spending"}, "category_classification"),
        (FinanceMerchant, {"source": "telepathy"}, "merchant_source"),
        (FinanceSecurityPrice, {"source": "astrology"}, "secprice_source"),
        (FinanceRecurringStream, {"direction": "sideways"}, "recurring_direction"),
        (FinanceBudget, {"period": "hourly"}, "budget_period"),
        (
            FinanceBudgetCategory,
            {"category_id": FinanceCategory, "payee_key": "starbucks"},
            "budgetcat_target",
        ),
        (FinanceSpendingBaseline, {"window_months": 5}, "baseline_window"),
        (FinanceInsight, {"severity": "apocalyptic"}, "insight_severity"),
        (FinanceImportProfile, {"source_format": "xlsx"}, "importprofile_format"),
        (
            FinanceImportProfile,
            {"amount_sign_convention": "backwards"},
            "importprofile_sign",
        ),
        (FinanceImportBatch, {"status": "exploded"}, "importbatch_status"),
    ],
)
async def test_a_value_outside_its_set_is_refused(
    model: Any, wrong: Fields, constraint: str, put: Put
) -> None:
    with pytest.raises(IntegrityError) as refused:
        await put(model, **wrong)

    assert (
        str(refused.value.orig) == f"CHECK constraint failed: ck_finance_{constraint}"
    )


MINE = {"owner_user_id": 1}


@pytest.mark.parametrize(
    ("model", "given", "key"),
    [
        (FinanceCurrency, {}, "code"),
        (
            FinanceInstitution,
            {"provider_institution_id": "ins_dup"},
            "provider provider_institution_id",
        ),
        (FinanceConnection, {"provider_item_id": "x"}, "provider provider_item_id"),
        (FinanceWebhookEvent, {"provider_event_id": "x"}, "provider provider_event_id"),
        (FinanceBalanceSnapshot, {}, "account_id balance_date"),
        (FinanceNetWorthSnapshot, {}, "owner_user_id as_of_date currency"),
        (FinanceLiabilityDetail, {}, "account_id"),
        (FinanceTransaction, {"external_id": "x"}, "account_id source external_id"),
        (FinanceTransaction, {"import_hash": "x"}, "account_id import_hash"),
        (FinanceTransactionSplit, {}, "parent_transaction_id sort_order"),
        (
            FinanceTransfer,
            {"from_transaction_id": FinanceTransaction},
            "from_transaction_id",
        ),
        (FinanceCategory, {}, "slug"),
        (FinanceCategory, MINE, "owner_user_id slug"),
        (FinanceCategoryAlias, MINE, "owner_user_id normalized_alias"),
        (FinanceMerchant, MINE, "owner_user_id normalized_name"),
        # Under two names, or the name would refuse it first.
        (
            FinanceMerchant,
            {"provider_merchant_id": "mch_amzn", "normalized_name": ("a", "b")},
            "source provider_merchant_id",
        ),
        (FinanceTag, {}, "owner_user_id normalized_name"),
        (FinanceTransactionTag, {}, "transaction_id tag_id"),
        (
            FinanceSecurity,
            {"provider_security_id": "x"},
            "provider provider_security_id",
        ),
        (FinanceSecurity, {"figi": "x"}, "figi"),
        (FinanceSecurityPrice, {}, "security_id price_date source"),
        (FinanceHolding, {}, "account_id security_id as_of_date"),
        (FinanceTrade, {"external_id": "x"}, "account_id source external_id"),
        (
            FinanceRecurringStream,
            {"account_id": FinanceAccount, "normalized_payee": "netflix"},
            "owner_user_id account_id direction normalized_payee",
        ),
        (FinanceBudget, {}, "owner_user_id name start_date"),
        (
            FinanceBudgetCategory,
            {"category_id": FinanceCategory},
            "budget_id category_id period_month",
        ),
        (
            FinanceBudgetCategory,
            {"payee_key": "starbucks"},
            "budget_id payee_key period_month",
        ),
        (FinanceInsight, {}, "owner_user_id dedup_key"),
        (FinanceImportBatch, {"file_sha256": "x"}, "owner_user_id file_sha256"),
        (FinanceImportBatchRow, {}, "import_batch_id row_number"),
        (FinanceAttachment, {"sha256": "x"}, "owner_user_id sha256"),
    ],
)
async def test_there_is_one_of_each_key(
    model: Any, given: Fields, key: str, put: Put
) -> None:
    first, again = [
        {k: v[n] if isinstance(v, tuple) else v for k, v in given.items()}
        for n in range(2)
    ]
    await put(model, **first)

    with pytest.raises(IntegrityError) as refused:
        await put(model, **again)

    columns = ", ".join(f"{model.__tablename__}.{column}" for column in key.split())
    assert str(refused.value.orig) == f"UNIQUE constraint failed: {columns}"


@pytest.mark.parametrize(
    ("model", "given"),
    [
        (FinanceConnection, {"provider_item_id": "item_y"}),
        (FinanceTransaction, {"external_id": "reuse_ext"}),
        (FinanceMerchant, MINE),
        (FinanceTag, {}),
    ],
)
async def test_a_deleted_row_gives_its_key_back(
    model: Any, given: Fields, put: Put
) -> None:
    first = await put(model, **given)
    first.deleted_at = utcnow()

    again = await put(model, **given)

    assert again.id != first.id


@pytest.mark.parametrize(
    ("model", "rows"),
    [
        # A row without the key is not held to it.
        (FinanceInstitution, ({}, {})),
        (FinanceTransaction, ({}, {})),
        (FinanceSecurity, ({}, {})),
        # A person's own may share the slug of everyone's, and of another's.
        (FinanceCategory, ({}, {"owner_user_id": 7}, {"owner_user_id": 8})),
        (
            FinanceBudgetCategory,
            ({"category_id": FinanceCategory}, {"payee_key": "starbucks"}),
        ),
        (FinanceTransactionSplit, ({"sort_order": 0}, {"sort_order": 1})),
    ],
)
async def test_these_stand_side_by_side(
    model: Any, rows: tuple[Fields, ...], put: Put, async_db_session: AsyncSession
) -> None:
    ids = {(await put(model, **row)).id for row in rows}

    assert ids <= {row.id for row in await rows_of(async_db_session, model)}
    assert len(ids) == len(rows)


@pytest.mark.parametrize(
    ("model", "given", "nowhere"),
    [
        (FinanceFxRate, {}, {"quote_currency": "nope"}),
        (
            FinanceTransaction,
            {"pending_transaction_id": FinanceTransaction},
            {"pending_transaction_id": 999_999},
        ),
        (FinanceTransactionSplit, {}, {"parent_transaction_id": 999_999}),
        (FinanceCategory, {"slug": "own"}, {"parent_id": 999_999}),
        (FinanceCategoryAlias, {}, {"category_id": 999_999}),
        (FinanceTransactionTag, {}, {"transaction_id": 999_999}),
        (FinanceTransactionTag, {}, {"tag_id": 999_999}),
        (FinanceHolding, {}, {"security_id": 999_999}),
        (
            FinanceInsight,
            {"related_stream_id": FinanceRecurringStream},
            {"related_stream_id": 999_999},
        ),
        (FinanceImportBatchRow, {}, {"import_batch_id": 999_999}),
    ],
)
async def test_a_row_points_only_at_what_is_there(
    model: Any, given: Fields, nowhere: Fields, put: Put, async_db_session: AsyncSession
) -> None:
    row = await put(model, **given)
    for column, value in nowhere.items():
        setattr(row, column, value)

    with pytest.raises(IntegrityError) as refused:
        await async_db_session.flush()

    assert str(refused.value.orig) == "FOREIGN KEY constraint failed"


def test_a_connection_prints_without_its_credentials() -> None:
    text = repr(
        FinanceConnection(
            provider="plaid",
            connection_type="oauth_access_token",
            access_token_encrypted="v2:supersecretciphertext",
        )
    )

    assert "supersecretciphertext" not in text
    assert "access_token_encrypted" in text and "'***'" in text
