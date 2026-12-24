"""The 2026-12-23 audit: a false "more dangerous" push, freezing rain called snow, towns nobody meant, rain an hour
late, and smaller ones."""

import subprocess
import sys
import textwrap
from datetime import UTC, datetime, timedelta

import httpx
import numpy as np
import pytest
from better_weather.core import cards, clock, commands, display, http, insight, places, report, science, travel, water
from better_weather.core import watch as watcher
from better_weather.core.places import Place
from better_weather.core.sources import intl_alerts, openmeteo
from conftest import ROOT
from soundings import all_soundings
from test_alerts_backup import ELSEWHERE, ev, nws_feature, row, serve
from test_intl_alerts import _ma_warning
from test_watch import CONFIG, RAIN, _at, _model, _serve_model

DSM = Place("Des Moines, IA", 41.6, -93.61, country="US", timezone="America/Chicago")


# --- pushes ---------------------------------------------------------------------------------------

def _tornado(**tags):
    feature = nws_feature("n1", "Tornado Warning", action="CON")
    feature["properties"]["parameters"] |= {k: [v] for k, v in tags.items()}
    return feature


def _copy():
    return serve(None, spot=[ev("Tornado Warning", "TO", "W", 12, ends_in=1)], rows=[ELSEWHERE, row("TO", "W", 12)])


def test_the_nws_coming_back_doesnt_make_a_warning_more_dangerous():
    """Iowa State's copy has no damage tags, so an unchanged warning read as "none", then as a step up."""
    http.set_transport_for_tests(serve([_tornado(tornadoDamageThreat="CONSIDERABLE")]))
    message, state = watcher.check(CONFIG, {})
    assert "TORNADO WARNING" in message
    for answers in (_copy(), serve([_tornado(tornadoDamageThreat="CONSIDERABLE")])):
        http.set_transport_for_tests(answers)
        message, state = watcher.check(CONFIG, state)
        assert message == ""
    http.set_transport_for_tests(serve([_tornado(tornadoDamageThreat="CATASTROPHIC")]))
    assert watcher.check(CONFIG, state)[0].startswith("🔺 This warning is now more dangerous.")


@pytest.mark.parametrize(("tags", "pushed"), [
    ({"tornadoDetection": "OBSERVED"}, False), ({"tornadoDamageThreat": "CATASTROPHIC"}, True)])
def test_a_warning_first_pushed_from_the_copy_is_raised_only_for_real_damage(tags, pushed):
    http.set_transport_for_tests(_copy())
    message, state = watcher.check(CONFIG, {})
    assert "TORNADO WARNING" in message
    http.set_transport_for_tests(serve([_tornado(**tags)]))
    assert watcher.check(CONFIG, state)[0].startswith("🔺") is pushed


@pytest.mark.parametrize(("code", "temp", "snow", "said"), [
    (66, -1.0, 0.0, "🧊 Freezing rain likely"), (61, 0.3, 0.0, "☔ Rain likely"), (73, 0.3, 0.4, "🌨️ Snow likely"),
    (71, 1.0, 0.0, "🌨️ Snow likely")])
def test_what_is_about_to_fall_is_called_what_it_is(code, temp, snow, said):
    _at("2026-12-20T13:20")
    model = _model("2026-12-20T13:00", [temp] * 4, chance=90, precip=0.6, snow=snow)
    model["hourly"]["weather_code"] = [code] * 4
    http.set_transport_for_tests(_serve_model(model))
    assert watcher.check(RAIN, {})[0].startswith(said)


# --- places ---------------------------------------------------------------------------------------

def _town(name, admin1, cc, population=None, feature="PPL"):
    country = {"ID": "Indonesia", "CO": "Colombia", "IN": "India"}.get(cc, cc)
    return {"name": name, "admin1": admin1, "country_code": cc, "country": country, "latitude": 10.0, "longitude": 20.0,
            "feature_code": feature, "timezone": "UTC", "population": population}


NADI = [_town("Nadiād", "Gujarat", "IN", 225_071), _town("Nadi", "Western", "FJ", 42_284),
        _town("Nadi", "Prachin Buri", "TH", 57_466)]
BATH = [_town("Bathinda", "Punjab", "IN", 285_788), _town("Bath", "England", "GB", 101_557),
        _town("Bath", "Maine", "US", 8_305)]
BALI = [_town("Bāli", "West Bengal", "IN", 296_973), _town("Bali", "Bali", "ID", 4_225_384, "ISL")]
MEDELLIN = [_town("Medellín", "Antioquia", "CO", 2_500_000), _town("Medellin", "Cebu", "PH", 50_000)]
MUNICH = [_town("Munich", "Bavaria", "DE", 1_505_005), _town("München", "Brandenburg", "DE")]


@pytest.mark.parametrize(("typed", "found", "name", "note"), [
    ("Nadi", NADI, "Nadi, Western, FJ", None),
    ("Bath", BATH, "Bath, England, GB", "Using Bath, England, GB. For Bath in the US, add the state, like 'Bath, ME'."),
    ("Bali", BALI, "Bali, Indonesia", None),
    ("Medellin", MEDELLIN, "Medellín, Antioquia, CO", None),
    ("Munchen", MUNICH, "Munich, Bavaria, DE", "Using Munich, Bavaria, DE."),
    ("New York City", [_town("New York", "New York", "US", 8_804_190)], "New York, NY", None),
])
def test_a_bare_name_is_the_place_by_that_name(monkeypatch, typed, found, name, note):
    monkeypatch.setattr(places.openmeteo, "geocode", lambda _name, count=10: found)
    place = places.resolve(typed)
    assert place.name == name
    assert place.note == note


def test_today_and_tomorrow_are_days_not_towns(monkeypatch, home):
    asked = []
    monkeypatch.setattr(commands.report, "now", lambda place, *_a: asked.append(("now", place.name)) or {"card": "c"})
    monkeypatch.setattr(commands.report, "forecast",
                        lambda place, *_a, days=7, **_k: asked.append((days, place.name)) or {"card": "c"})
    for words in ("now", "today", "Tonight", "tomorrow", "week"):
        assert commands.run(words) == "c"
    assert [what for what, _ in asked] == ["now", "now", "now", 2, 7]
    assert len({name for _, name in asked}) == 1, "all of them home"


def test_two_programs_saving_places_at_once_lose_none(tmp_path):
    code = textwrap.dedent(f"""
        import sys
        sys.path.insert(0, {str(ROOT / "tests")!r})
        import conftest
        from pathlib import Path
        from better_weather.core import places, settings
        settings.set_data_dir(Path({str(tmp_path)!r}))
        for i in range(25):
            places.save_place(sys.argv[1] + str(i), places.Place("Ames, IA", 42.03, -93.62, "US"))
    """)
    running = [subprocess.Popen([sys.executable, "-B", "-c", code, who]) for who in "ab"]
    assert [p.wait(60) for p in running] == [0, 0]
    from better_weather.core import settings
    settings.set_data_dir(tmp_path)
    assert len(places.saved_places()) == 50


# --- the hour the rain falls in ---------------------------------------------------------------------

def test_open_meteos_rain_belongs_to_the_hour_before_its_time():
    """Its docs: "a rain code at 14:00 reflects precipitation accumulated from 13:00 to 14:00"."""
    block = {"time": ["12:00", "13:00", "14:00", "15:00"], "temperature_2m": [1, 2, 3, 4],
             "precipitation": [0, 0, 2.5, 0], "precipitation_probability": [5, 10, 90, 20],
             "precipitation_member01": [0, 0, 1, 0], "weather_code": [0, 1, 63, 3]}
    got = openmeteo.from_each_time(block)
    assert got["time"] == block["time"] and got["temperature_2m"] == [1, 2, 3, 4]
    assert got["precipitation"] == [0, 2.5, 0, None] and got["precipitation_member01"] == [0, 1, 0, None]
    assert got["precipitation_probability"] == [10, 90, 20, None]
    assert got["weather_code"] == [0, 63, 3, 3], "clear at noon, rain from 1 PM, cloudy after it"
    assert openmeteo.from_each_time({}) == {} and block["precipitation"] == [0, 0, 2.5, 0]


def test_the_hourly_card_has_the_rain_in_its_own_hour(home):
    clock.freeze_for_tests(datetime(2026, 11, 15, 12, 5, tzinfo=UTC))
    times = [f"2026-11-15T{h:02d}:00" for h in range(12, 18)]
    om = {"timezone": "UTC", "utc_offset_seconds": 0, "current": {}, "daily": {"time": []},
          "hourly": {"time": times, "temperature_2m": [10] * 6, "precipitation_probability": [0, 0, 90, 0, 0, 0],
                     "precipitation": [0, 0, 3, 0, 0, 0], "weather_code": [3, 3, 63, 3, 3, 3]}}
    http.set_transport_for_tests(httpx.MockTransport(
        lambda r: httpx.Response(200, json=om) if "open-meteo" in str(r.url) else httpx.Response(404)))
    paris = Place("Paris, FR", 48.85, 2.35, country="FR", timezone="UTC")
    hours = report.forecast(paris, "us", "12h", hourly=True, hours=4)["hours"]
    assert [(h["time"], h.get("precip_chance_pct"), h["sky"]) for h in hours] == [
        ("12 PM", 0, "Overcast"), ("1 PM", 90, "Rain"), ("2 PM", 0, "Overcast"), ("3 PM", 0, "Overcast")]


# --- the best time to go out ------------------------------------------------------------------------

def test_nobody_is_told_to_grill_at_night(monkeypatch):
    clock.freeze_for_tests(datetime(2026, 7, 4, 17, 0, tzinfo=UTC))   # noon in Des Moines
    times = [(datetime(2026, 7, 4) + timedelta(hours=h)).isoformat(timespec="minutes") for h in range(96)]
    om = {"timezone": "America/Chicago", "utc_offset_seconds": -18000,
          "hourly": {"time": times, "apparent_temperature": [22] * 96, "is_day": [1] * 96}}
    http.set_transport_for_tests(httpx.MockTransport(lambda r: httpx.Response(200, json=om)))
    windows = insight.best_time(DSM, "grill", "us", "12h", days=2)["best_windows"]
    assert [(w["from"], w["to"], w["hours"]) for w in windows] == [("4 PM", "9 PM", 5), ("tomorrow 4 PM", "9 PM", 5)]


def test_a_window_past_midnight_says_which_day_it_ends():
    clock.freeze_for_tests(datetime(2026, 12, 9, 18, 0, tzinfo=UTC))
    times = [(datetime(2026, 12, 9) + timedelta(hours=h)).isoformat(timespec="minutes") for h in range(72)]
    om = {"timezone": "America/Chicago", "utc_offset_seconds": -21600,
          "hourly": {"time": times, "apparent_temperature": [5] * 72,
                     "is_day": [int(7 <= h % 24 < 17) for h in range(72)]}}
    http.set_transport_for_tests(httpx.MockTransport(lambda r: httpx.Response(200, json=om)))
    first = insight.best_time(DSM, "stargazing", "us", "12h", days=1)["best_windows"][0]
    assert first["to"].startswith("tomorrow ") and first["to"].endswith("AM")


def test_likely_ranges_below_zero_can_be_read():
    assert insight._range(31, 38) == "31–38°" and insight._range(-9, -2) == "-9 to -2°"
    assert insight._range(-3, 4) == "-3 to 4°" and insight._range(0, 0) == "0°"
    day = {"day": "Fri Dec 25", "temperature_confidence": "high", "high_likely_range": "3–9°", "runs": 80,
           "chance_any_precip_pct": 40, "falls_as": "snow"}
    card = cards.confidence_card({"place": {"name": "Fargo, ND"}, "days": [day]})
    assert "❄️ 40%" in card and "☔" not in card


# --- warnings abroad --------------------------------------------------------------------------------

def test_a_red_warning_is_never_cut_off_behind_yellow_ones(home):
    warnings = [_ma_warning(f"Yellow {i}", 2, ["Berlin"]) for i in range(6)] + [_ma_warning("Hurricane gusts", 4,
                                                                                           ["Berlin"])]
    http.set_transport_for_tests(httpx.MockTransport(
        lambda r: httpx.Response(200, json={"warnings": warnings}) if "meteoalarm" in str(r.url)
        else httpx.Response(404)))
    berlin = Place("Berlin, DE", 52.52, 13.41, country="DE", timezone="Europe/Berlin")
    assert intl_alerts.europe("DE", 52.52, 13.41, ("Berlin",))["region_name_matches"][0]["level"] == "red"
    for card in (report.alerts(berlin, None, "12h")["card"], report.now(berlin, "us", "12h")["card"],
                 report.forecast(berlin, "us", "12h")["card"]):
        assert "🔴 **Hurricane gusts**" in card and "🟡 **Yellow 0**" in card
        assert card.index("Hurricane") < card.index("Yellow")


def test_a_forecast_abroad_says_when_the_warnings_couldnt_be_checked(home):
    http.set_transport_for_tests(httpx.MockTransport(lambda r: httpx.Response(503)))
    toronto = Place("Toronto, ON", 43.65, -79.38, country="CA", timezone="America/Toronto")
    r = report.forecast(toronto, "metric", "24h")
    assert any("Official alerts could not be checked" in n for n in r["notes"]) and "⚠️" in r["card"]


# --- flying ----------------------------------------------------------------------------------------

FAA = b"""<AIRPORT_STATUS_INFORMATION><Delay_type><Name>Airport Closures</Name><Airport_Closure_List>
<Airport><ARPT>SNA</ARPT><Reason>!SNA 12/050 SNA AD AP CLSD DLY 0700-1415 2612220700-2612241415</Reason>
<Start>Dec 22 at 07:00 UTC.</Start><Reopen>Dec 24 at 14:15 UTC.</Reopen></Airport>
<Airport><ARPT>LAS</ARPT><Reason>!LAS 10/160 LAS AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR 702-261-7775
2610281926-2701272300</Reason><Start>Oct 28 at 19:26 UTC.</Start><Reopen>Jan 27 at 23:00 UTC.</Reopen></Airport>
<Airport><ARPT>HNL</ARPT><Reason>!HNL 11/427 HNL AD AP CLSD TO V-22 VTOL 2611261248-2712291800</Reason></Airport>
<Airport><ARPT>XXX</ARPT><Reason>!XXX 11/427 XXX AD AP CLSD TO SKED ACR 2611261248-2712291800</Reason></Airport>
</Airport_Closure_List></Delay_type></AIRPORT_STATUS_INFORMATION>"""


def test_an_airport_closed_only_to_private_planes_isnt_called_closed():
    from zoneinfo import ZoneInfo

    clock.freeze_for_tests(datetime(2026, 12, 24, 1, 26, tzinfo=UTC))
    travel._faa_cache.update(at=0.0, body=b"")
    http.set_transport_for_tests(httpx.MockTransport(lambda r: httpx.Response(200, content=FAA)))
    west = ZoneInfo("America/Los_Angeles")

    def lines(code):
        return cards._faa(travel.faa_status(code, west))

    assert lines("LAS") == ["✅ No delays or closures reported",
                            "ℹ️ Closed only to some private planes, not to airline flights"]
    assert lines("HNL")[1] == "ℹ️ Closed only to some aircraft (V-22 VTOL), not to airline flights"
    assert lines("SNA") == ["🛑 **Airport closed** · every day 11 PM to 6:15 AM, until tomorrow 6:15 AM"]
    assert lines("XXX")[0].startswith("🛑 **Airport closed**"), "closed to airlines is closed"


def _flying(now, *groups):
    return cards.travel_card({"airport": {"airport": "KSFO", "now": {"flight_category": now},
                                          "forecast": list(groups)}})


def test_fog_now_or_after_a_passing_group_isnt_left_out():
    fog = {"from": "now", "to": "11 PM", "type": "temporarily", "flight_category": "LIFR", "ceiling_ft": 200}
    card = _flying("VFR: good flying weather", fog, {"from": "11 PM", "flight_category": "LIFR", "ceiling_ft": 200})
    assert "🟣 **Until 11 PM** (temporarily) · very low clouds" in card
    assert "🟣 **11 PM** · very low clouds" in card, "the lasting fog, not taken as said by the passing one"
    calm = _flying("VFR: good flying weather", {"from": "now", "to": "11 PM", "flight_category": "VFR"},
                   {"from": "11 PM", "flight_category": "VFR"})
    assert calm.count("\n") == 1, "nothing changes: only the report"


def test_an_arrival_names_its_day(home):
    clock.freeze_for_tests(datetime(2026, 12, 24, 1, 0, tzinfo=UTC))   # Wednesday evening at home, Thursday there
    times = [(datetime(2026, 12, 24) + timedelta(hours=h)).isoformat(timespec="minutes") for h in range(72)]
    om = {"timezone": "Asia/Tokyo", "utc_offset_seconds": 32400,
          "hourly": {"time": times, "temperature_2m": list(range(72)), "precipitation_probability": list(range(72))}}
    http.set_transport_for_tests(httpx.MockTransport(
        lambda r: httpx.Response(200, json=om) if "open-meteo" in str(r.url) else httpx.Response(503)))
    r = travel.arrival(Place("Tokyo, JP", 35.7, 139.7, country="JP", timezone="Asia/Tokyo"), "2026-12-25T15:00",
                       "metric", "12h")
    assert r["arriving"] == "Fri Dec 25, 3 PM"
    assert r["expected"]["temp"] == "39°C" and r["expected"]["precip_chance_pct"] == 40, "3 PM, and the rain from then"


# --- smaller ones ------------------------------------------------------------------------------------

def test_metric_answers_have_no_feet_in_the_water(monkeypatch):
    gauge = {"lid": "A", "name": "River", "latitude": 41.6, "longitude": -93.6, "status": {
        "observed": {"primary": 10, "primaryUnit": "ft", "floodCategory": "no_flooding"},
        "forecast": {"primary": 27, "primaryUnit": "ft", "floodCategory": "minor"}}}
    detail = {"flood": {"categories": {"minor": {"stage": 24}}}}
    http.set_transport_for_tests(httpx.MockTransport(lambda r: httpx.Response(
        200, json={"gauges": [gauge]} if r.url.path.endswith("/gauges") else detail)))
    river = water.rivers(DSM, "metric")["gauges"][0]
    assert river["level_now"] == "3.0 m" and river["forecast"] == "8.2 m, minor flooding"
    assert river["flood_stages_m"] == {"minor": 7.3} and "flood_stages_ft" not in river
    card = cards.water_card({"place": {"name": "Des Moines, IA"}, "rivers": {"gauges": [river]},
                             "tides": {"station": "Near",
                                       "next": [{"time": "9 AM", "type": "high", "height_m": 1.71}]}})
    assert "floods at 7.3 m" in card and "9 AM · 1.7 m" in card and " ft" not in card


def test_partly_cloudy_isnt_drawn_as_overcast():
    assert display.icon("Partly cloudy") == "⛅" and display.icon("Partly Cloudy", False) == "☁️"
    assert display.icon("Mostly Cloudy") == "☁️" and display.icon("Partly Sunny then Chance Rain") == "🌧️"


def test_a_storm_south_of_the_equator_is_the_mirror_image_of_the_same_one_north():
    s = {k: np.array(v, dtype=float) for k, v in next(iter(all_soundings().values())).items()}
    north, south = science.compute(s), science.compute({**s, "v": -s["v"]}, south=True)
    for key in ("srh1", "srh3", "shear6", "stp", "scp", "ecape"):
        assert south[key] == pytest.approx(north[key]), key
    assert south["storm"] == pytest.approx((north["storm"][0], -north["storm"][1]))


def test_an_absurd_number_of_days_ago_is_a_plain_answer():
    from better_weather.core import climate

    today = datetime(2026, 12, 23).date()
    assert climate.parse_day("3 days ago", today).isoformat() == "2026-12-20"
    for text in ("99999999999 days ago", "999999 days ago"):
        with pytest.raises(ValueError, match="too long ago"):
            climate.parse_day(text, today)
