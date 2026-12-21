"""0.9.6: places typed without a comma, and the audit's fixes (false all-clears, stale and replaced alerts, DST, TAF
categories, the cache's size)."""

import itertools
import json
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from better_weather.core import (
    cache,
    clock,
    commands,
    display,
    http,
    insight,
    places,
    report,
    travel,
    units,
    watch,
)
from better_weather.core.sources import nws, openmeteo
from fixturekit import load_index
from test_cards import KDSM_OBS, _obs, serve
from test_report_tools import call


def _city(name, admin1, cc, country, lat=45.0, lon=-75.0):
    return {"name": name, "admin1": admin1, "country_code": cc, "country": country, "latitude": lat,
            "longitude": lon, "timezone": "America/Toronto"}


WORLD = {
    "toronto": [_city("Toronto", "Ontario", "CA", "Canada"), _city("Toronto", "Ohio", "US", "United States")],
    "london": [_city("London", "England", "GB", "United Kingdom"), _city("London", "Ontario", "CA", "Canada")],
    "paris": [_city("Paris", "Île-de-France", "FR", "France"), _city("Paris", "Texas", "US", "United States")],
    "vancouver": [_city("Vancouver", "Washington", "US", "United States"),
                  _city("Vancouver", "British Columbia", "CA", "Canada")],
    "auckland": [_city("Auckland", "Auckland", "NZ", "New Zealand")],
    "kansas": [_city("Kansas", "Oklahoma", "US", "United States")],
}


def _fake(monkeypatch):
    monkeypatch.setattr(places.openmeteo, "geocode", lambda name, count=10: WORLD.get(name.strip().lower(), []))


def test_a_province_or_country_without_a_comma(monkeypatch):
    _fake(monkeypatch)
    assert places.resolve("toronto on").country == "CA"
    assert places.resolve("london ontario").country == "CA"
    assert places.resolve("london uk").country == "GB"
    assert places.resolve("paris france").country == "FR"
    assert places.resolve("vancouver bc").country == "CA"
    assert places.resolve("vancouver british columbia").country == "CA"
    assert places.resolve("auckland new zealand").country == "NZ", "a two-word country"


def test_a_word_that_is_not_a_region_stays_part_of_the_name(monkeypatch):
    _fake(monkeypatch)
    assert places.in_region(WORLD["toronto"][0], "on")
    assert not places.in_region(WORLD["toronto"][0], "onta"), "never a prefix"
    assert not places.in_region(WORLD["kansas"][0], "city")
    assert places.split_region("vancouver british columbia") == [
        ("vancouver", "british columbia"), ("vancouver british", "columbia")]
    assert places.split_region("toronto") == [] and places.split_region("a, b") == []
    try:
        places.resolve("kansas city")
    except places.PlaceError as exc:
        assert "kansas city" in str(exc)
    else:
        raise AssertionError("no place by that name: it must not become Kansas, Oklahoma")


def test_a_report_without_wind_keeps_the_wind_chill(home):
    """KOUN's 2026-12-01 report had no wind and no wind chill: "feels like" vanished on a windy night."""
    def windy(data):  # the recorded model hour is nearly calm: give it a 20 km/h wind
        data["current"]["wind_speed_10m"] = 20.0
        return data

    forecast = next(k for k in load_index() if k.startswith("api.open-meteo.com/v1/forecast?current="))
    serve({KDSM_OBS: _obs(windSpeed=None, windDirection=None, windGust=None, windChill=None, temperature=-2.0),
           **{k: windy for k in load_index() if k.startswith(forecast.split("latitude")[0])}})
    r = call("weather")
    assert r["current"]["source"] == "NWS station report" and r["current"]["feels_like"] is not None
    assert int(r["current"]["feels_like"].rstrip("°F")) < int(r["current"]["temp"].rstrip("°F"))
    assert units.heat_or_chill_c(-2.0, 60.0, None) is None, "with no wind at all there's nothing to say"


def test_a_place_label_resolves_to_itself(monkeypatch):
    """The labels the plugin shows ("Waterloo, Ontario, CA") are saved and typed back."""
    rows = [_city("Waterloo", "Iowa", "US", "United States", 42.5, -92.3),
            _city("Waterloo", "Ontario", "CA", "Canada", 43.5, -80.5),
            _city("Berlin", "New Hampshire", "US", "United States", 44.5, -71.2),
            _city("Berlin", "State of Berlin", "DE", "Germany", 52.5, 13.4)]
    monkeypatch.setattr(places.openmeteo, "geocode",
                        lambda name, count=10: [r for r in rows if r["name"].lower() == name.strip().lower()])
    for row in (rows[1], rows[3]):
        found = places.resolve(places._label(row))
        assert (found.country, found.note) == (row["country_code"], None), places._label(row)


# --- no false all-clear on severe weather ---------------------------------------------------------------------

DSM = places.Place("Des Moines, IA", 41.6, -93.6, "US", "Iowa", "America/Chicago")


def _all_down(**answers):
    """Every service down, except the URLs holding one of these words."""
    def handler(request):
        for word, body in answers.items():
            if word in str(request.url):
                return httpx.Response(200, json=body)
        return httpx.Response(503)

    http.set_transport_for_tests(httpx.MockTransport(handler))


def test_severe_with_nothing_answering_claims_nothing(home):
    _all_down()
    r = report.severe(DSM, "us", "12h")
    assert "Models show" not in r["summary"] and "No severe" not in r["summary"]
    assert "official watches and warnings, the SPC outlook, the model forecast" in r["summary"]
    assert "sources" not in r, "SPC isn't a source when none of its outlooks answered"
    said = commands.run("severe 41.6,-93.6")
    assert "⚠️ Couldn't check: official watches and warnings" in said and "Don't take this as an all-clear" in said


def test_severe_says_only_what_was_read():
    assert report.severe_text({}, failed=[report.NO_SPC]).splitlines() == [
        "No watches or warnings are in effect.", "Models show no thunderstorms in the next 48 hours.",
        "⚠️ Couldn't check: the SPC outlook. Don't take this as an all-clear."]
    assert report.severe_text({}, alerts_checked=False) == (
        "Models show no thunderstorms in the next 48 hours (official warnings weren't checked here).")


# --- stale copies and replaced events ---------------------------------------------------------------------------

def _saved_alerts(features=(), age=570):
    """The grid lookup and an alerts answer saved a while ago, then every service down."""
    c = cache.get_cache()
    c.put("https://api.weather.gov/points/41.6,-93.6", 200,
          json.dumps({"properties": {"timeZone": "America/Chicago", "gridId": "DMX"}}))
    key = http.cache_key("https://api.weather.gov/alerts/active", {"point": "41.6,-93.6", "status": "actual"})
    c.put(key, 200, json.dumps({"features": list(features)}), fetched=time.time() - age)
    _all_down()


def test_a_saved_copy_of_alerts_is_never_a_green_check(home):
    _saved_alerts()
    r = report.alerts(DSM, None, "12h")
    assert "✅" not in r["card"] and "⚠️ NWS alerts could not be refreshed" in r["card"] and "summary" not in r
    r = report.now(DSM, "us", "12h")
    assert "✅" not in r["card"] and "saved copy from 10 min ago" in r["card"]
    r = report.severe(DSM, "us", "12h")
    assert "No watches" not in r["summary"] and "only a saved copy" in r["summary"]


def test_an_arrival_with_only_a_saved_copy_does_not_say_there_are_no_alerts(monkeypatch):
    now = clock.now_utc().replace(minute=0, second=0, microsecond=0, tzinfo=None)
    data = {"timezone": "GMT", "utc_offset_seconds": 0,
            "hourly": {"time": [(now + timedelta(hours=h)).isoformat(timespec="minutes") for h in range(48)]}}
    monkeypatch.setattr(travel.openmeteo, "forecast", lambda *a: http.Fetched(data, "u", time.time()))
    monkeypatch.setattr(travel.nws, "alerts_at",
                        lambda lat, lon: http.Fetched({"features": []}, "u", time.time() - 570, True))
    r = travel.arrival(DSM, None, "us", "12h")
    assert "alerts_there_now" not in r and r["notes"][0].startswith("⚠️ NWS alerts could not be refreshed")


def test_a_saved_copy_abroad_is_not_a_green_check():
    toronto = places.Place("Toronto, Ontario, CA", 43.7, -79.4, country="CA", timezone="America/Toronto")
    oslo = places.Place("Oslo, NO", 59.91, 10.75, country="NO", timezone="Europe/Oslo")
    for url, params in ((report.intl_alerts.ECCC, {"f": "json", "limit": 200, "bbox": "-79.420,43.680,-79.380,43.720"}),
                        (report.intl_alerts.METEOALARM.format(slug="norway"), None)):
        cache.get_cache().put(http.cache_key(url, params), 200, '{"features":[],"warnings":[]}',
                              fetched=time.time() - 12 * 60 if params is None else time.time() - 5 * 60)
    _all_down()
    for place in (toronto, oslo):
        r = report.alerts(place, None, "12h")
        assert "✅" not in r["card"] and "⚠️" in r["card"] and "summary" not in r, place.name


def _vtec(ident, event, action, sig, etn):
    return {"properties": {"id": ident, "event": event, "status": "Actual", "messageType": "Alert",
                           "severity": "Moderate", "headline": f"{event} headline",
                           "onset": "2026-11-15T03:00:00-06:00", "ends": "2026-11-17T15:00:00-06:00",
                           "parameters": {"VTEC": [f"/O.{action}.KDMX.GL.{sig}.{etn}.261115T0900Z-261117T2100Z/"]}}}


def test_replaced_and_cancelled_events_are_not_shown_as_active():
    data = {"features": [_vtec("a", "Gale Watch", "UPG", "A", "0035"), _vtec("b", "Gale Warning", "NEW", "W", "0045"),
                         _vtec("c", "Gale Warning", "CAN", "W", "0044")]}
    assert [a["id"] for a in nws.normalize_alerts(data)] == ["b"]
    assert len(nws.normalize_alerts(data, replaced=True)) == 3


def test_the_watcher_still_hears_an_upgrade_listed_as_an_alert():
    config = {"name": "Marquette, MI", "lat": 41.6, "lon": -93.6, "timezone": "America/Detroit", "level": "watches"}
    _all_down(alerts={"features": [_vtec("g1", "Gale Watch", "NEW", "A", "0035")]})
    _, state = watch.check(config, {})
    _all_down(alerts={"features": [_vtec("g2", "Gale Warning", "NEW", "W", "0045"),
                                   _vtec("g3", "Gale Watch", "UPG", "A", "0035")]})
    message, state = watch.check(config, state)
    assert "⬆️ Gale Watch for Marquette, MI was upgraded to Gale Warning." in message
    assert list(state["sent"]) == ["KDMX.GL.W.0045"]


# --- Open-Meteo's one offset ------------------------------------------------------------------------------------

def _one_offset(first: str, hours: int, offset: int):
    """The instants from *first* (UTC), written the way Open-Meteo does: all with one offset."""
    start = datetime.fromisoformat(first) + timedelta(seconds=offset)
    return [(start + timedelta(hours=h)).isoformat(timespec="minutes") for h in range(hours)]


def test_times_past_a_dst_change_are_on_the_places_clock():
    # asked in December (GMT-6 for every time): Des Moines' Oct 31 sunrise came back as 06:45; it was 7:45 CDT
    data = openmeteo.local_times({
        "timezone": "America/Chicago", "utc_offset_seconds": -21600,
        "current": {"time": "2026-12-01T01:00", "temperature_2m": 1},
        "daily": {"time": ["2026-10-31", "2026-11-02"], "sunrise": ["2026-10-31T06:45", "2026-11-02T06:47"]},
        "hourly": {"time": _one_offset("2026-11-01T05:00", 4, -21600), "temperature_2m": [1, 2, 3, 4]}})
    assert data["daily"] == {"time": ["2026-10-31", "2026-11-02"],
                             "sunrise": ["2026-10-31T07:45", "2026-11-02T06:47"]}
    assert data["current"] == {"time": "2026-12-01T01:00", "temperature_2m": 1}
    stamps = data["hourly"]["time"]
    assert stamps == ["2026-11-01T00:00", "2026-11-01T01:00", "2026-11-01T01:00-06:00", "2026-11-01T02:00"]
    tz = ZoneInfo("America/Chicago")
    instants = [units.in_zone(units.parse_time(s), tz).timestamp() for s in stamps]
    assert [b - a for a, b in itertools.pairwise(instants)] == [3600] * 3


def test_consumers_get_the_corrected_times():
    clock.freeze_for_tests(datetime(2027, 3, 14, 3, 0, tzinfo=UTC))  # Saturday 9 PM CST, the night clocks jump
    om = {"timezone": "America/Chicago", "utc_offset_seconds": -21600,
          "daily": {"time": ["2027-03-14"], "sunrise": ["2027-03-14T06:28"], "sunset": ["2027-03-14T18:18"]},
          "hourly": {"time": _one_offset("2027-03-14T06:00", 5, -21600), "apparent_temperature": [15] * 5,
                     "is_day": [1] * 5}}
    _all_down(**{"open-meteo": om})
    got = openmeteo.forecast(41.6, -93.6, 3).data
    assert got["daily"]["sunrise"] == ["2027-03-14T07:28"]
    assert [t[11:] for t in got["hourly"]["time"]] == ["00:00", "01:00", "03:00", "04:00", "05:00"]
    windows = insight.best_time(DSM, "outdoor", "us", "12h")["best_windows"]
    assert [w["hours"] for w in windows] == [5], "the jump from 1 AM to 3 AM doesn't split a window"


# --- the hourly card, airport forecasts, the cache --------------------------------------------------------------

def test_a_metric_forecast_card_says_celsius_and_a_us_one_stays_as_it_was():
    """A bare '11° / 9°' for Paris read as Fahrenheit (2026-12-16); the compact lines carry no unit of their own."""
    days = [{"day": "Thu Dec 17", "high": 11, "low": 9, "sky": "Light rain", "precip_chance_pct": 53}]
    hours = [{"time": "5 AM", "temp": 10, "sky": "Cloudy"}]
    place = {"name": "Paris"}
    def head(**r):
        return display.forecast_card({"place": place, **r}).splitlines()[0]

    assert head(days=days, units="metric") == "**Paris** · forecast · °C"
    assert head(hours=hours, units="metric") == "**Paris** · next 1 hours · °C"
    assert head(days=days, units="us") == "**Paris** · forecast"
    assert head(days=days) == "**Paris** · forecast"


def test_the_hourly_card_shows_its_warnings():
    card = display.forecast_card({"place": {"name": "Ames"}, "hours": [{"time": "1 AM", "temp": 40, "sky": "Clear"}],
                                  "notes": ["⚠️ NWS hourly forecast could not be refreshed", "an aside"]})
    assert card.splitlines()[-1] == "⚠️ NWS hourly forecast could not be refreshed" and "aside" not in card


def _group(start, end, change=None, visib="", clouds=(), **more):
    return {"timeFrom": start, "timeTo": end, "fcstChange": change, "visib": visib, "clouds": list(clouds), **more}


def test_a_passing_taf_group_takes_what_it_leaves_out_from_the_forecast():
    low = [{"cover": "BKN", "base": 1000}]
    base = _group(0, 100, visib="6+", clouds=low)  # EGLL, 2026-12-01: 9999 BKN010
    cat = travel._taf_category
    assert cat(_group(0, 50, "TEMPO"), [base]) == "MVFR", "wind only: was 'VFR'"
    assert cat(_group(0, 50, "TEMPO", visib=2.49), [base]) == "IFR"
    assert cat(_group(0, 50, "PROB", clouds=[{"cover": "BKN", "base": 600}]), [base]) == "IFR"
    # it changes during the group: the worst of the two, and the old one until a BECMG is complete
    clear = _group(40, 100, "BECMG", visib="6+", clouds=[{"cover": "NSC", "base": None}], timeBec=60)
    assert cat(_group(50, 90, "TEMPO"), [_group(0, 40, visib="6+", clouds=low), clear]) == "MVFR"
    assert cat(_group(60, 90, "TEMPO"), [_group(0, 40, visib="6+", clouds=low), clear]) == "VFR"
    # nothing to take it from: no category rather than a good one; fog hiding the sky is a ceiling
    assert cat(_group(0, 50, "TEMPO"), []) is None
    assert cat(_group(0, 50, "TEMPO", visib="6+"), [_group(0, 100, visib="6+")]) is None
    assert cat(_group(0, 50, "TEMPO", visib=0.5), []) == "LIFR"
    assert travel._ceiling_ft([{"cover": "OVX", "base": None}], 200) == 200


def test_the_cache_is_pruned_as_it_writes_and_held_to_a_size(monkeypatch):
    c = cache.use_memory_cache_for_tests()
    monkeypatch.setattr(cache, "PRUNE_EVERY_WRITES", 10)
    monkeypatch.setattr(cache, "MAX_BYTES", 1024 * 1024)
    c.put("grid", 200, "x" * 2000, fetched=time.time() - 3600)  # old but small: the last to go
    c.put("ancient", 200, "x", fetched=time.time() - cache.MAX_KEEP_SECONDS - 1)
    for i in range(100):
        c.put(f"big{i}", 200, "x" * 100_000, fetched=time.time() - 100 + i)
    assert c.get("ancient") is None and c.get("grid") is not None
    assert c.get("big99") is not None and c.get("big0") is None
    assert c.stats()["entries"] <= 21, "never more than the cap plus the writes since the last prune"
    c.put("later", 200, "x", fetched=time.time() - cache.MAX_KEEP_SECONDS - 1)
    monkeypatch.setattr(cache, "PRUNE_EVERY_S", 0)  # an hour on
    c.put("one more", 200, "x")
    assert c.get("later") is None


def test_a_dotted_state_code_is_the_state():
    assert places._state_code("D.C.") == "DC" and places._state_code("n.y.") == "NY"
    assert places._state_code("U.S.") is None and places._state_code("St.") is None


def test_metar_fog_heights_are_hundreds_of_feet_and_old_taf_fog_does_not_linger():
    from better_weather.core import travel

    lisbon = {"vertVis": 2, "clouds": [{"cover": "OVX", "base": 200}]}  # VV002, LPPT 2026-12-01
    assert travel._ceiling_ft(lisbon["clouds"], travel._metar_vert_vis(lisbon)) == 200
    assert travel._metar_vert_vis({"vertVis": 1, "clouds": []}) == 100
    lifted = {"visib": "6+", "vertVis": 100, "clouds": [{"cover": "FEW", "base": 1200}]}  # "BECMG 9999 NSW FEW012"
    assert travel._taf_vert_vis(lifted) is None and travel._merged_category(lifted, lifted) == "VFR"
    fog = {"visib": 0.12, "vertVis": 100, "clouds": [{"cover": "OVX", "base": None}]}
    assert travel._merged_category(fog, fog) == "LIFR"


def test_the_region_reading_takes_only_that_name(monkeypatch):
    def city(name, admin1, cc, country):
        return {"name": name, "admin1": admin1, "country_code": cc, "country": country, "latitude": 45.0,
                "longitude": -75.0, "timezone": "America/Toronto"}

    world = {"north": [city("Northampton", "England", "GB", "United Kingdom")],
             "hamilton on": [city("Hamilton-on-Forth", "Tasmania", "AU", "Australia")],
             "hamilton": [city("Hamilton", "Ontario", "CA", "Canada")],
             "montreal": [city("Montréal", "Quebec", "CA", "Canada")]}
    monkeypatch.setattr(places.openmeteo, "geocode", lambda name, count=10: world.get(name.strip().lower(), []))
    try:
        places.resolve("north england")
    except places.PlaceError:
        pass
    else:
        raise AssertionError("'north england' is no place by that name: never Northampton")
    assert places.resolve("hamilton on").country == "CA"
    assert places.resolve("montreal quebec").country == "CA"


def test_a_country_spelled_out_is_not_said_twice():
    def label(name, cc, country):
        return places._label({"name": name, "country_code": cc, "country": country})

    assert label("Malta", "MT", "Malta") == "Malta" and label("Canada", "CA", "Canada") == "Canada"
    assert label("The Netherlands", "NL", "The Netherlands") == "The Netherlands"
    assert label("Valletta", "MT", "Malta") == "Valletta, Malta"


def test_the_nightly_live_check_skips_a_source_that_turned_the_runner_away():
    """Open-Meteo answered GitHub's shared address "429 Daily API request limit exceeded" (2026-12-06): not a bug."""
    from test_live import _unreachable

    limited = {"card": "**London** · forecast\n⚠️ No forecast source answered; try again in a minute",
               "notes": ["Open-Meteo forecast unavailable (HTTP 429: Daily API request limit exceeded.)",
                         "⚠️ No forecast source answered; try again in a minute"]}
    assert _unreachable(limited)
    assert _unreachable({"error": "network error: ConnectTimeout"})
    assert not _unreachable({"days": [{}, {}, {}], "notes": ["Model forecast unavailable right now"]}), "real data"
    assert not _unreachable({"error": "Which place in Iowa?"}) and not _unreachable("text")
