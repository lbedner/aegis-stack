"""Tests for the payee name a group SUGGESTS.

``normalize_payee`` deliberately destroys punctuation and case - it is a
dedup key, and "the goal is a key, not a pretty display name". Building
the suggested display name out of that key inherits the damage:
"McDonald's" normalizes to "MCDONALD S" and title-cases back to
"Mcdonald S", which is then what gets saved as the payee. Confirmed live
on two payees, "Mcdonald S" (368 transactions) and "Wendy S" (183).

The sample descriptor still has the original spelling, so the fix is to
prefer it when it is already a human-written name rather than a bank's
all-caps blob.
"""

import pytest

from app.services.finance.utils import suggested_payee_name


@pytest.mark.parametrize(
    ("key", "sample", "name"),
    [
        ("MCDONALD S", "McDonald's", "McDonald's"),
        ("WENDY S", "Wendy's", "Wendy's"),
        # ``str.capitalize`` would flatten these.
        ("SHOPRITE", "ShopRite", "ShopRite"),
        ("IHEARTMEDIA", "iHeartMedia", "iHeartMedia"),
        # An all-caps sample carries no case worth keeping, and usually
        # trails a store number and a city.
        ("TARGET", "TARGET POUGHKEEPSIE NY", "Target"),
        # Mixed case, and still not a name anybody would choose.
        (
            "DOORDASH CROWN FRIEDSAN FRANCIS",
            "DOORDASH*CROWN FRIEDSAN FRANCIS NT_KBVL6WXU +16506819470",
            "Doordash Crown Friedsan Francis",
        ),
        # A card or store number.
        ("SQ JOES", "Sq *Joes 0093", "Sq Joes"),
        ("TARGET", None, "Target"),
        ("TARGET", "", "Target"),
        ("", "", ""),
    ],
)
def test_the_sample_is_kept_only_when_it_is_a_name(
    key: str, sample: str | None, name: str
) -> None:
    assert suggested_payee_name(key, sample) == name
