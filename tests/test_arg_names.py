"""A question about a place is answered for that place, or not at all: never quietly for home.

12-23: a model called weather with {"place": "Kiev, Ukraine"} and got a normal card for Des Moines. For alerts that is a
false all-clear.
"""

import json

import pytest
from better_weather.core import places, schemas, tools

BY_NAME = {s["name"]: s["parameters"]["properties"] for s in schemas.ALL}
HANDLERS = dict(tools.TOOLS)
# every tool that answers for a place, with what else it needs
PLACED = {name: ({"activity": "run"} if name == "weather_best_time" else {}) for name, props in BY_NAME.items()
          if "location" in props and name != "weather_places"}


class Asked(places.PlaceError):
    """Stops a tool once it has said which place it wants."""


@pytest.fixture
def asked(monkeypatch):
    seen = []

    def resolve(text=None, lat=None, lon=None, **_):
        seen.append((text, lat, lon))
        raise Asked("stop")

    monkeypatch.setattr(places, "resolve", resolve)
    return seen


def call(tool, args):
    return json.loads(HANDLERS[tool](args))


def test_thirteen_tools_answer_for_a_place():
    assert len(PLACED) == 13 and set(HANDLERS) == set(BY_NAME)


@pytest.mark.parametrize("tool", PLACED)
@pytest.mark.parametrize("key", ["place", "city"])
def test_another_word_for_location_is_that_place(asked, tool, key):
    call(tool, {key: "Kyiv, Ukraine", **PLACED[tool]})
    assert asked == [("Kyiv, Ukraine", None, None)]


@pytest.mark.parametrize("tool", PLACED)
@pytest.mark.parametrize("args", [
    {"where": "Kyiv, Ukraine"}, {"arguments": {"location": "Kyiv, Ukraine"}}, {"Location ": "Kyiv, Ukraine"},
    {"location": "Kyiv, Ukraine", "town": "Lviv"}, {"location": "Kyiv, Ukraine", "place": "Lviv, Ukraine"},
    {"lat": 50.45}, {"lon": 30.52}, {"lat": 50.45, "lon": ""}])
def test_what_isnt_understood_is_said_and_nothing_is_looked_up(asked, tool, args):
    r = call(tool, {**args, **PLACED[tool]})
    assert asked == [], "it went looking for a place"
    assert set(r) == {"error", "hint"} and "bug" not in json.dumps(r)
    assert "location" in json.dumps(r)


@pytest.mark.parametrize("tool", PLACED)
@pytest.mark.parametrize("args", [
    {}, {"location": ""}, {"location": None}, {"place": ""}, {"city": None, "town": None}])
def test_no_place_is_still_home(asked, tool, args):
    call(tool, {**args, **PLACED[tool]})
    assert len(asked) == 1 and not asked[0][0] and asked[0][1:] == (None, None)


def test_coordinates_still_work(asked):
    call("weather", {"lat": 50.45, "lon": 30.52})
    call("weather", {"latitude": "50.45", "longitude": "30.52"})
    call("weather", {"location": "Kyiv", "place": "kyiv "})  # the same place said twice
    assert asked == [(None, 50.45, 30.52), (None, "50.45", "30.52"), ("Kyiv", None, None)]


def test_the_error_names_what_the_tool_takes():
    r = call("weather_alerts", {"town": "Kyiv"})
    assert r["error"] == "weather_alerts doesn't take 'town', so nothing was looked up."
    assert r["hint"] == "It takes: location, state. Call it again with those names."


def test_tools_without_a_place_dont_pretend(monkeypatch, asked):
    # the scorecard is home's: it can't be Chicago's
    assert "doesn't take 'location'" in call("weather_scorecard", {"location": "Chicago, IL"})["error"]
    assert "doesn't take 'place'" in call("weather_scorecard", {"place": "Chicago, IL"})["error"]
    # a trip has a destination, and "place" could be either end
    assert "doesn't take 'place'" in call("weather_travel", {"airport": "KDSM", "place": "Chicago, IL"})["error"]
    assert asked == []


def test_a_place_is_saved_under_either_word(monkeypatch):
    saved = []
    monkeypatch.setattr(places, "resolve", lambda text=None, *a, **k: places.Place(str(text), 41.7, -93.6))
    monkeypatch.setattr(places, "save_place", lambda name, place: saved.append((name, place.name)) or {})
    assert call("weather_places", {"action": "save", "name": "work", "place": "Ankeny, IA"})["ok"] is True
    assert saved == [("work", "Ankeny, IA")]


def test_every_documented_argument_is_taken(asked):
    for tool, props in BY_NAME.items():
        assert "doesn't take" not in call(tool, dict.fromkeys(props, "1")).get("error", ""), tool
