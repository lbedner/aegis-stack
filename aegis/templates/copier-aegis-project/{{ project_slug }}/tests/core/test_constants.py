"""A country outside the hand-written names still gets its flag: the flag is
arithmetic on the code, and only the name comes from the list."""

import pytest

from app.core.constants import country_flag, country_label, country_parts

US, DE, KG = "\U0001f1fa\U0001f1f8", "\U0001f1e9\U0001f1ea", "\U0001f1f0\U0001f1ec"


@pytest.mark.parametrize(
    ("code", "flag", "name", "label"),
    [
        ("US", US, "United States", f"{US} United States"),
        ("de", DE, "Germany", f"{DE} Germany"),
        ("KG", KG, "KG", f"{KG} KG"),  # not in the list
        ("ZZZ", "", "ZZZ", "ZZZ"),  # not a country
        ("", "", "", ""),
    ],
)
def test_a_country_is_shown_by_its_flag_and_name(
    code: str, flag: str, name: str, label: str
) -> None:
    assert country_flag(code) == flag
    assert country_parts(code) == (flag, name)
    assert country_label(code) == label
