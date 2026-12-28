"""The locale a machine's setting picks, and that each locale is whole."""

import pytest

from aegis.core.components import COMPONENTS
from aegis.core.plugins.spec import PluginSpec
from aegis.core.services import SERVICES
from aegis.i18n import registry
from aegis.i18n.locales import AVAILABLE_LOCALES
from aegis.i18n.locales.en import MESSAGES as EN_MESSAGES

# Whatever region, encoding or modifier follows the language.
SETTINGS = {
    "en": "en en_US en-GB en_US.UTF-8 en.UTF-8 en_US.UTF-8@euro",
    "zh": "zh zh_CN zh-Hans zh_CN.UTF-8",
    "zh_Hant": "zh_TW zh_HK zh-Hant zh_MO zh_TW.UTF-8 zh_HK.UTF-8 zh_TW.Big5",
    "ja": "ja ja_JP ja_JP.UTF-8 ja-JP ja_JP.EUC-JP",
    "ko": "ko ko_KR ko_KR.UTF-8 ko-KR",
    "es": "es es_ES es-MX es_AR es_ES.UTF-8",
    "de": "de de_DE de-DE de_AT de_CH de_DE.UTF-8 de_DE.UTF-8@euro",
    "ru": "ru ru_RU ru-RU ru_RU.UTF-8 ru_RU.KOI8-R",
    "fr": "fr fr_FR fr-FR fr_FR.UTF-8 fr_CA",
}


@pytest.mark.parametrize(
    ("setting", "locale"),
    [(setting, locale) for locale, all_ in SETTINGS.items() for setting in all_.split()]
    # One there is no translation for is English.
    + [("xx", "en"), ("pt_BR", "en"), ("sv_SE", "en")],
)
def test_the_locale_a_setting_picks(setting: str, locale: str) -> None:
    assert registry._normalize_locale(setting) == locale


def test_every_locale_can_be_picked() -> None:
    assert set(SETTINGS) == AVAILABLE_LOCALES


@pytest.mark.parametrize("locale", sorted(AVAILABLE_LOCALES))
def test_a_locale_says_every_message(locale: str) -> None:
    registry._load_locale(locale)
    messages = registry._messages[locale]

    assert messages.keys() == EN_MESSAGES.keys()
    assert [key for key, text in messages.items() if not text.strip()] == []


@pytest.mark.parametrize(
    ("key", "spec"),
    [(f"component.{n}", s) for n, s in COMPONENTS.items()]
    + [(f"service.{n}", s) for n, s in SERVICES.items()],
)
def test_spec_description_matches_locale(key: str, spec: PluginSpec) -> None:
    """Every registered spec's one-liner is a locale key with the same text.

    Prompts read the locale; the spec is only the fallback, so the two
    drifting means some flows show different copy than others.
    """
    assert EN_MESSAGES.get(key) == spec.description
