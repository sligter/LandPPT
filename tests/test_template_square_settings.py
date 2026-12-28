import pytest

from landppt.services.community_service import (
    DEFAULT_TEMPLATE_SQUARE_URL,
    community_service,
)


def test_template_square_defaults_to_enabled_official_url():
    settings = community_service._normalize_settings({})

    assert settings["template_square_enabled"] is True
    assert settings["template_square_url"] == DEFAULT_TEMPLATE_SQUARE_URL


@pytest.mark.parametrize(
    "value, expected",
    [
        ("templates.example.com", "https://templates.example.com"),
        (" http://10.0.0.2:8080/square ", "http://10.0.0.2:8080/square"),
        ("", DEFAULT_TEMPLATE_SQUARE_URL),
        ("ftp://example.com", DEFAULT_TEMPLATE_SQUARE_URL),
        ("https://[broken", DEFAULT_TEMPLATE_SQUARE_URL),
    ],
)
def test_template_square_url_is_normalized(value, expected):
    settings = community_service._normalize_settings({"template_square_url": value})

    assert settings["template_square_url"] == expected
