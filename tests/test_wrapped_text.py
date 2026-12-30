"""The NWS wraps its text after a hyphen too (2026-12-30: "low-\\nlying" reached a chat as "low- lying")."""

import pytest
from better_weather.core import display
from better_weather.core.sources import nws


@pytest.mark.parametrize(("raw", "read"), [
    ("shorelines and low-\nlying coastal areas", "shorelines and low-lying coastal areas"),
    ("west-  \r\n  facing beaches", "west-facing beaches"),
    ("Gusts of 50-\n60 mph", "Gusts of 50-60 mph"),
    ("from 7 AM -\n1 PM", "from 7 AM -\n1 PM"),  # a dash of its own
    ("* WHAT...Snow.\n- Roads will be slick.", "* WHAT...Snow.\n- Roads will be slick."),  # a list
    ("Leave now.-\n\nStay away.", "Leave now.-\n\nStay away."),
    ("  one line\nand the next  ", "one line\nand the next"),
    (None, ""),
])
def test_words_broken_at_a_hyphen_are_whole_again(raw, read):
    assert nws.whole_words(raw) == read


def test_a_warning_says_low_lying_everywhere_it_is_shown():
    [alert] = nws.normalize_alerts({"features": [{"properties": {
        "id": "a", "status": "Actual", "messageType": "Alert", "event": "Coastal Flood Advisory", "severity": "Minor",
        "description": "* WHAT...Minor coastal flooding.\n\n* WHERE...Shorelines and low-\nlying coastal areas.",
        "instruction": "Do not drive through flood-\nprone roads."}}]})
    assert "low-lying coastal areas" in alert["description"] and alert["description"].count("\n") == 2
    assert alert["instruction"] == "Do not drive through flood-prone roads."
    assert "- " not in (display.expected(alert["description"], 280) or "")
