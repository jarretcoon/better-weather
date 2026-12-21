"""The 2026-12-21 audit: places in the wrong state, warnings that got worse in silence, and smaller ones."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from better_weather.core import clock, http, insight, places, report, travel, units, watch, water
from better_weather.core.places import Place
from better_weather.core.sources import intl_alerts
from test_watch import CONFIG, _feature, _serve

DSM = Place("Des Moines, IA", 41.6, -93.61, country="US", timezone="America/Chicago")


def _town(name, admin1, cc="US", country="United States"):
    return {"name": name, "admin1": admin1, "country_code": cc, "country": country, "latitude": 40.0,
            "longitude": -90.0, "feature_code": "PPL", "timezone": "America/Chicago"}


def _search(monkeypatch, everywhere, first=10):
    def geocode(name, count=10):
        return [r for r in everywhere if r["name"].lower() == name.strip().lower()][:first if count == 10 else count]

    monkeypatch.setattr(places.openmeteo, "geocode", geocode)


def test_a_smaller_town_is_found_in_the_state_that_was_named(monkeypatch):
    """Jackson, WY is the 13th Jackson: its alerts came back as "✅ No active alerts for Jackson, MS"."""
    _search(monkeypatch, [_town("Jackson", "Mississippi")] * 12 + [_town("Jackson", "Wyoming")])
    assert places.resolve("Jackson, WY").region == "Wyoming"
    assert places.resolve("Jackson Wyoming").region == "Wyoming"
    with pytest.raises(places.PlaceError, match="Couldn't find 'Jackson' in Iowa"):
        places.resolve("Jackson, IA")   # never the one in another state


def test_a_zip_after_the_state_keeps_the_state(monkeypatch):
    _search(monkeypatch, [_town("Portland", "Oregon"), _town("Portland", "Maine")])
    for text in ("Portland, ME 04101", "Portland, ME, 04101", "Portland, ME 04101-1234"):
        assert places.resolve(text).region == "Maine", text


def test_a_zip_in_a_territory(monkeypatch):
    _search(monkeypatch, [_town("96910", "", "GU", "Guam")])
    assert places.resolve("96910").country == "GU"


def _tagged(ident, threat, detection="OBSERVED", action="CON"):
    f = _feature(ident, "Tornado Warning", vtec_action=action, msg="Update")
    f["properties"]["parameters"] |= {"tornadoDamageThreat": [threat], "tornadoDetection": [detection]}
    return f


def test_a_warning_raised_to_an_emergency_is_pushed_again_once():
    http.set_transport_for_tests(_serve([_feature("a1", "Tornado Warning")]))
    _, state = watch.check(CONFIG, {})
    http.set_transport_for_tests(_serve([_tagged("a2", "CATASTROPHIC")]))
    message, state = watch.check(CONFIG, state)
    assert message.startswith("🔺 This warning is now more dangerous.\n🚨 TORNADO WARNING")
    assert "catastrophic" in message
    assert watch.check(CONFIG, state)[0] == ""
    http.set_transport_for_tests(_serve([_tagged("a3", "CONSIDERABLE")]))
    assert watch.check(CONFIG, state)[0] == "", "easing off isn't news"


def test_a_state_saved_before_threats_were_kept_stays_quiet():
    http.set_transport_for_tests(_serve([_tagged("a1", "CATASTROPHIC")]))
    _, state = watch.check(CONFIG, {})
    for key in ("threat", "starts"):
        next(iter(state["sent"].values())).pop(key)
    assert watch.check(CONFIG, state)[0] == ""


def test_a_storm_that_starts_sooner_is_pushed():
    def storm(onset):
        return _serve([_feature("w1", "Winter Storm Warning", phen="WS", onset=onset,
                                ends="2026-11-18T06:00:00-06:00")])

    http.set_transport_for_tests(storm("2026-11-17T00:00:00-06:00"))
    _, state = watch.check(CONFIG, {})
    http.set_transport_for_tests(storm("2026-11-16T12:00:00-06:00"))
    message, state = watch.check(CONFIG, state)
    assert message == "⏩ Winter Storm Warning for Des Moines, IA starts sooner: from tomorrow 12 PM."
    assert watch.check(CONFIG, state)[0] == ""


def test_a_failed_grid_lookup_does_not_cost_the_alerts():
    storm = _feature("w1", "Winter Storm Warning", phen="WS")

    def handler(request):
        if "/points/" in str(request.url):
            return httpx.Response(500, json={})
        if "alerts/active" in str(request.url):
            return httpx.Response(200, json={"features": [storm]})
        return httpx.Response(503)

    http.set_transport_for_tests(httpx.MockTransport(handler))
    for answer in (report.now(DSM, "us", "12h"), report.severe(DSM, "us", "12h"), report.forecast(DSM, "us", "12h")):
        assert "Winter Storm Warning" in answer["card"], answer["card"]


def test_a_far_off_time_names_its_date():
    now = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
    said = {d: units.day_clock(now + timedelta(days=d), "12h", now) for d in (-3, -1, 0, 1, 2, 6, 9)}
    assert said == {-3: "Fri Dec 18 3 PM", -1: "yesterday 3 PM", 0: "3 PM", 1: "tomorrow 3 PM", 2: "Wed 3 PM",
                    6: "Sun 3 PM", 9: "Wed Dec 30 3 PM"}


def test_sicily_is_sicilia(monkeypatch):
    warning = {"alert": {"msgType": "Alert", "info": [{
        "language": "en-GB", "event": "Yellow thunderstorm warning", "expires": "2027-12-22T00:00:00+00:00",
        "parameter": [{"valueName": "awareness_level", "value": "2; yellow; Moderate"}],
        "area": [{"areaDesc": "Sicilia"}]}]}}
    monkeypatch.setattr(intl_alerts, "_feed", lambda url: (clock.now_utc().timestamp(), {"warnings": [warning]}))
    found = intl_alerts.europe("IT", 38.1, 13.4, ("Palermo", "Palermo", "Sicily"))
    assert [a["event"] for a in found["region_name_matches"]] == ["Yellow thunderstorm warning"]


def test_waves_look_ahead_not_back():
    clock.freeze_for_tests(datetime(2026, 11, 15, 20, 0, tzinfo=UTC))
    hours = [datetime(2026, 11, 15) + timedelta(hours=h) for h in range(72)]
    body = {"timezone": "GMT", "utc_offset_seconds": 0, "current": {"wave_height": 1.0},
            "hourly": {"time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours],
                       "wave_height": [4.0 if i < 12 else 2.0 if i == 60 else 1.0 for i in range(72)]}}
    http.set_transport_for_tests(httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert water.waves(Place("X", 33.0, -79.0, country="US"), "metric")["highest_next_48h"] == "2.0 m"


def test_noon_is_day_where_the_sun_sets_after_midnight():
    fairbanks = ("02:57", "00:47")
    assert [h for h in range(24) if not report._is_daytime(fairbanks, h)] == [1, 2]


def test_model_runs_are_matched_by_date():
    clock.freeze_for_tests(datetime(2026, 12, 21, 18, 0, tzinfo=UTC))
    days = {"gfs": ["2026-12-20", "2026-12-21"], "ecmwf": ["2026-12-21", "2026-12-22"]}

    def handler(request):
        model = next(m for m in days if m in str(request.url))
        highs = [{"2026-12-20": -30.0, "2026-12-21": 0.0, "2026-12-22": 20.0}[d] for d in days[model]]
        return httpx.Response(200, json={"timezone": "America/Chicago", "daily": {
            "time": days[model], "temperature_2m_max": highs, "temperature_2m_min": highs,
            "precipitation_sum": [0, 0]}})

    http.set_transport_for_tests(httpx.MockTransport(handler))
    first = insight.confidence(DSM, "metric", 2)["days"][0]
    assert first["day"] == "Mon Dec 21" and first["high_likely_range"] == "0–0°"


def test_a_trip_says_when_the_alert_there_starts():
    clock.freeze_for_tests(datetime(2026, 11, 15, 18, 0, tzinfo=UTC))
    storm = _feature("w1", "Winter Storm Warning", phen="WS", onset="2026-11-16T12:00:00-06:00",
                     ends="2026-11-17T06:00:00-06:00")

    def handler(request):
        url = str(request.url)
        if "alerts/active" in url:
            return httpx.Response(200, json={"features": [storm]})
        if "/points/" in url:
            return httpx.Response(200, json={"properties": {"gridId": "DMX", "timeZone": "America/Chicago"}})
        return httpx.Response(200, json={"timezone": "America/Chicago", "utc_offset_seconds": -21600,
                                         "hourly": {"time": ["2026-11-15T12:00"], "temperature_2m": [1.0]}})

    http.set_transport_for_tests(httpx.MockTransport(handler))
    trip = travel.arrival(DSM, None, "us", "12h")
    assert trip["alerts_there"] == [{"event": "Winter Storm Warning", "starts": "tomorrow 12 PM", "ends": "Tue 6 AM",
                                     "upcoming": True}], json.dumps(trip)
