"""Every tool hands the chat a finished card (0.10.0): before, only now, forecast and alerts did, and the AI made up
its own layout for storm risk, air, history, confidence, best times, travel, water and storm science."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from better_weather.core import cards, display, insight, units

PLACE = {"name": "Des Moines, IA"}
STORM = ("* WHAT...Heavy snow expected. Total\nsnow accumulations between 3 and 6 inches.\n\n* WHERE...Portions of "
         "central Iowa.\n\n* WHEN...From midnight.\n\n* IMPACTS...Plan on slippery road conditions.")


def _day(name, dow, temp, sky, pop=0, detail="", high=True):
    return {"name": name, "_dow": dow, "temp": temp, "high_or_low": "high" if high else "low", "sky": sky,
            "precip_chance_pct": pop, "detail": detail}


def test_an_alert_says_what_to_expect():
    assert display.expected(STORM) == "Heavy snow expected. Total snow accumulations between 3 and 6 inches."
    assert display.expected("HAZARD...70 mph wind gusts.\n\nSOURCE...Radar indicated.") == "70 mph wind gusts."
    assert display.expected(" ".join(STORM.split())) == display.expected(STORM)   # a long list's texts come joined up
    assert display.expected("Gusts to 100 km/h.") is None and display.expected(None) is None
    assert display.expected("* WHAT..." + "One sentence here. " * 30, 60) == ("One sentence here. " * 3).strip()
    card = display.alerts_card({"where": "Des Moines, IA", "alerts": [
        {"event": "Winter Storm Warning", "ends": "Thu 6 AM", "description": STORM,
         "headline": "WINTER STORM WARNING IN EFFECT UNTIL 6 AM THURSDAY"}]})
    assert card.splitlines() == [
        "**Des Moines, IA** · alerts", "⚠️ **Winter Storm Warning** until Thu 6 AM",
        "   Heavy snow expected. Total snow accumulations between 3 and 6 inches.",
        "   Impacts: Plan on slippery road conditions."]


def test_a_shouted_headline_is_said_calmly_and_an_empty_one_is_left_out():
    card = display.alerts_card({"where": "Ames", "alerts": [
        {"event": "Special Weather Statement", "headline": "SNOWFALL RESULTING IN HAZARDOUS TRAVEL"},
        {"event": "Wind Advisory", "headline": "Wind Advisory issued December 21 at 2:00PM CST"}]})
    assert "   Snowfall resulting in hazardous travel" in card and "issued December" not in card


def test_warnings_come_before_the_numbers_on_the_now_card():
    r = {"place": PLACE, "as_of": "3 PM", "current": {"temp": "46°F", "sky": "Clear", "humidity_pct": 66},
         "alerts": [{"event": "Winter Storm Warning", "until": "Thu 6 AM", "what": "Heavy snow expected."}],
         "_next_hours": [{}, {"time": "11 PM", "sky": "Rain", "temp": 33, "precip_chance_pct": 60}, {},
                         {"time": "tomorrow 1 AM", "sky": "Snow", "temp": 31, "precip_chance_pct": 90}, {},
                         {"time": "tomorrow 3 AM", "sky": "Snow", "temp": 30, "precip_chance_pct": 90}]}
    lines = display.now_card(r).splitlines()
    assert lines[1:3] == ["⚠️ **Winter Storm Warning** until Thu 6 AM", "   Heavy snow expected."]
    assert "💧 66% humidity" in "\n".join(lines)
    hours = next(line for line in lines if line.startswith("⏱️"))
    assert hours == "⏱️ 11 PM 🌧️ 33° ☔ 60% · tomorrow 1 AM 🌨️ 31° ❄️ 90% · 3 AM 🌨️ 30° ❄️ 90%"


def test_snow_that_waits_for_the_night_and_its_amount_get_their_own_lines():
    card = display.forecast_card({"place": PLACE, "alerts": [{"event": "Winter Storm Warning", "until": "Thu 6 AM"}],
                                  "periods": [
        _day("Tuesday", "Tue", 61, "Mostly Cloudy then Slight Chance Light Rain", 23),
        _day("Tuesday Night", "Tue", 27, "Rain then Patchy Blowing Snow", 100, "North wind, with gusts as high as 35 "
             "mph. New snow accumulation of less than one inch possible.", high=False),
        _day("Wednesday", "Wed", 32, "Light Snow", 99, "New snow accumulation of 2 to 4 inches possible."),
        _day("Wednesday Night", "Wed", 16, "Mostly Cloudy", 19, "New snow accumulation of less than half an inch "
             "possible.", high=False)]})
    assert card.splitlines() == [
        "**Des Moines, IA** · forecast", "⚠️ **Winter Storm Warning** until Thu 6 AM", "",
        "**Tue** 🌧️ 61° / 27° · Mostly cloudy, then slight chance light rain · ☔ 23%",
        "   🌙 Night: rain, then patchy blowing snow · ☔ 100% · ❄️ under 1 inch of snow · 💨 gusts to 35 mph",
        "**Wed** 🌨️ 32° / 16° · Light snow · ❄️ 99%", "   ❄️ 2 to 4 inches of snow"]


@pytest.mark.parametrize(("detail", "want"), [
    ("New rainfall amounts between a tenth and quarter of an inch possible.", []),
    ("New rainfall amounts between 1 and 2 inches possible.", ["☔ between 1 and 2 inches of rain"]),
    ("West wind 10 mph, with gusts as high as 20 mph.", []),
    ("West wind 40 km/h, with gusts as high as 60 km/h.", ["💨 gusts to 60 km/h"]),
    ("New snow accumulation of 6 to 8 cm possible.", ["❄️ 6 to 8 cm of snow"]), (None, [])])
def test_extras_are_what_people_plan_around(detail, want):
    assert display._extras({"detail": detail}) == want


def test_storm_risk_names_the_days_and_never_clears_what_it_couldnt_read():
    outlook = [{"day": 1, "level": 3, "risk": "Slight risk (2 of 5)", "valid_from": "2 PM", "valid_to": "tomorrow 6 AM",
                "hazards": {"tornado": {"chance_within_25_miles_pct": 5}, "hail": {"chance_within_25_miles_pct": 0}}},
               {"day": 2, "level": 0, "risk": "No thunderstorms expected", "valid_from": "tomorrow 6 AM"},
               {"day": 3, "level": 0, "risk": "No thunderstorms expected", "valid_from": "Wed 6 AM"}]
    r = {"place": PLACE, "spc_outlook": outlook, "model_next_48h": {"max_gust": "45 mph", "max_gust_at": "3 AM"}}
    card = cards.severe_card(r, True, [])
    assert card.splitlines() == [
        "**Des Moines, IA** · storm risk", "🟡 **Today** · Slight risk (2 of 5) · tornado 5% within 25 mi",
        "✅ **Tomorrow** · No thunderstorms expected", "✅ **Wed** · No thunderstorms expected",
        "💨 Gusts to 45 mph around 3 AM", "✅ No watches or warnings"]
    unread = cards.severe_card(r, False, ["official watches and warnings"])
    assert "No watches" not in unread and "Don't take this as an all-clear" in unread
    small_hours = outlook[0] | {"valid_from": "yesterday 7 PM", "valid_to": "6 AM"}
    assert "**Until 6 AM**" in cards.severe_card({"place": PLACE, "spc_outlook": [small_hours]}, True, [])


@pytest.mark.parametrize("zone", ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"])
@pytest.mark.parametrize("start", [datetime(2027, 1, 1, tzinfo=UTC), datetime(2027, 7, 1, tzinfo=UTC)])
def test_storm_days_have_the_right_name_around_the_clock(zone, start):
    """An outlook day runs from 12Z to 12Z and comes out at 06Z (day 1), 07Z (day 2), about 08:30Z (day 3)."""
    tz = ZoneInfo(zone)
    for half_hours in range(96):
        utc = start + timedelta(minutes=30 * half_hours)
        now, seen = utc.astimezone(tz), {}
        for n, out_at in ((1, 6.0), (2, 7.0), (3, 8.5)):
            issued = utc - timedelta(hours=out_at)
            begins = issued.replace(hour=12, minute=0) + timedelta(days=n - 1)
            if begins in seen:  # left out by spc.risk_at: a newer one is about this day
                continue
            ends = begins + timedelta(days=1)
            seen[begins] = cards._risk_day({"day": n, "valid_from": units.day_clock(begins.astimezone(tz), "12h", now),
                                            "valid_to": units.day_clock(ends.astimezone(tz), "12h", now)})
        for begins, name in seen.items():
            noon = (begins + timedelta(hours=6)).astimezone(tz)
            ahead = (noon.date() - now.date()).days
            right = {-1: f"Until {units.clock((begins + timedelta(days=1)).astimezone(tz), '12h')}", 0: "Today",
                     1: "Tomorrow"}.get(ahead, f"{noon:%a}")
            assert name == right, f"{now:%a %H:%M} {zone}"
        assert len(set(seen.values())) == len(seen)


def test_the_other_cards():
    air = cards.air_card({"place": PLACE, "air_quality": {"index": 60, "category": "Moderate", "scale": "US AQI"},
                          "next_24h_worst_air": {"value": 120, "at": "9 PM",
                                                 "category": "Unhealthy for sensitive groups"},
                          "uv_now": {"index": 0.0}, "next_24h_peak_uv": {"value": 6.1, "level": "High", "at": "1 PM"}})
    assert air.splitlines()[1:] == ["🟡 **60 Moderate** (US AQI)",
                                    "📈 Worst in the next 24 h: 🟠 120 Unhealthy for sensitive groups around 9 PM",
                                    "☀️ UV peaks at 6.1 (high) around 1 PM"]
    day = cards.history_card({"place": PLACE, "from": "2026-12-21", "to": "2026-12-21", "units": "us",
                              "days": [{"high": 51, "low": 31, "precip": "0.00 in"}],
                              "normals_and_records": {"normal_high": 34, "normal_low": 18, "high_vs_normal": 17}})
    assert "High **51°F** · low 31° · dry" in day and "17° warmer than normal" in day
    sure = cards.confidence_card({"place": PLACE, "units": "us", "days": [
        {"day": "Wed Dec 23", "runs": 82, "high_likely_range": "32–39°", "low_likely_range": "16–20°",
         "temperature_confidence": "high", "chance_any_precip_pct": 100, "chance_any_snow_pct": 100,
         "chance_two_inches_plus_pct": 84}]})
    assert "🟢 **Wed** 32–39° / 16–20° · ❄️ 100% (84% for 2+ in)" in sure
    trip = cards.travel_card({"airport": {"airport": "KORD", "faa_status": [
        {"type": "Ground Delay Programs", "Reason": "snow", "Avg": "1 hour"}], "now": {"flight_category": "IFR: poor"}},
        "destination": {"place": PLACE, "arriving": "5 PM", "expected": {"temp": "31°F", "sky": "Snow"},
                        "notes": ["⚠️ Couldn't check alerts at the destination"]}})
    assert "🛑 **Ground Delay Programs** · snow · about 1 hour" in trip and "🔴 **Now** · low clouds" in trip
    assert "✅ No alerts" not in trip and "⚠️ Couldn't check alerts" in trip   # unread isn't clear
    river = cards.water_card({"place": PLACE, "rivers": {"gauges": [
        {"name": "Raccoon River (in MHHW)", "level_now": "13.0 ft", "status": "minor flooding",
         "forecast": "16.5 ft, moderate flooding"}]}, "notes": ["Tides unavailable (timeout)"]})
    assert "🟠 **Raccoon River** 13.0 ft · minor flooding · forecast 16.5 ft, moderate flooding" in river
    assert "⚠️ Tides couldn't be checked right now" in river
    assert "|" not in air + day + sure + trip + river


def test_an_error_gets_no_card():
    assert cards.attach({"error": "No."}, cards.air_card) == {"error": "No."}


def test_stargaze_is_stargazing():
    """The skill and the tool both say "stargaze", which fell through to "outdoor": a daytime answer (2026-12-21)."""
    assert insight.activity_name("stargaze") == "stargazing" and insight.activity_name("Car wash") == "car_wash"
