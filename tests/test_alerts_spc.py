import json
from types import SimpleNamespace

import httpx
import pytest
from better_weather.core import http, report
from better_weather.core.places import Place
from better_weather.core.sources import nws, spc


def _alert(ident, event, severity="Moderate", message="Alert", refs=(), **params):
    return {"properties": {
        "id": ident, "event": event, "severity": severity, "status": "Actual", "messageType": message,
        "references": [{"identifier": r} for r in refs], "headline": f"{event} headline",
        "description": "desc", "instruction": "Take shelter now." if "Tornado" in event else "",
        "ends": "2026-11-15T15:00:00-06:00", "parameters": {k: [v] for k, v in params.items()},
    }}


def test_updates_are_kept_and_replace_what_they_reference():
    data = {"features": [
        _alert("a1", "Wind Advisory"),
        _alert("a2", "Wind Advisory", message="Update", refs=["a1"]),
        _alert("w1", "Winter Storm Watch"),
    ]}
    out = nws.normalize_alerts(data)
    assert {a["id"] for a in out} == {"a2", "w1"}  # the update survives, the original it replaced does not


def test_life_threatening_warnings_sort_first():
    data = {"features": [
        _alert("1", "Frost Advisory", "Minor"),
        _alert("2", "Severe Thunderstorm Warning", "Severe", maxHailSize="1.00"),
        _alert("3", "Tornado Warning", "Extreme", tornadoDetection="RADAR INDICATED"),
        _alert("4", "Tornado Watch", "Severe"),
    ]}
    out = nws.normalize_alerts(data)
    assert out[0]["event"] == "Tornado Warning" and out[0]["life_threatening"]
    assert out[0]["details"]["tornadoDetection"] == "RADAR INDICATED"
    assert out[0]["instruction"] == "Take shelter now."
    assert [a["event"] for a in out][1:3] == ["Severe Thunderstorm Warning", "Tornado Watch"]
    assert out[-1]["event"] == "Frost Advisory"


def test_cancellations_and_tests_are_dropped():
    cancel = _alert("c", "Flood Warning", message="Cancel")
    test_msg = _alert("t", "Tornado Warning")
    test_msg["properties"]["status"] = "Test"
    assert nws.normalize_alerts({"features": [cancel, test_msg]}) == []


def _square(cx, cy, r):
    return [[[cx - r, cy - r], [cx + r, cy - r], [cx + r, cy + r], [cx - r, cy + r], [cx - r, cy - r]]]


def _outlook(*features, on=15):
    return {"features": [{"type": "Feature", "properties": {
        "LABEL": label, "LABEL2": label2, "VALID_ISO": f"2026-11-{on}T12:00:00+00:00",
        "EXPIRE_ISO": f"2026-11-{on + 1}T12:00:00+00:00"},
        "geometry": {"type": "Polygon", "coordinates": geom}} for label, label2, geom in features]}


def test_spc_risk_is_checked_at_the_exact_point():
    lon, lat = -93.6, 41.6
    outlooks = {
        "day1otlk_cat": _outlook(("TSTM", "General", _square(lon, lat, 5)),
                                 ("MRGL", "Marginal", _square(lon, lat, 3)),
                                 ("SLGT", "Slight", _square(lon, lat, 1)),
                                 ("ENH", "Enhanced", _square(lon + 4, lat, 0.5))),
        "day1otlk_torn": _outlook(("0.02", "2%", _square(lon, lat, 3)), ("0.05", "5%", _square(lon, lat, 1)),
                                  ("SIGN", "Significant", _square(lon, lat, 1))),
        "day1otlk_wind": _outlook(("0.15", "15%", _square(lon, lat, 2))),
        "day1otlk_hail": _outlook(),
        "day2otlk_cat": _outlook(("MRGL", "Marginal", _square(lon + 10, lat, 1)), on=16),
        "day3otlk_cat": _outlook(),
    }

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1].replace(".nolyr.geojson", "")
        return httpx.Response(200, content=json.dumps(outlooks[name]).encode())

    http.set_transport_for_tests(httpx.MockTransport(handler))
    risk = spc.risk_at(lat, lon)
    day1, day2, day3 = risk["days"]
    assert day1["category"] == "SLGT" and day1["level"] == 3  # not ENH: that polygon is elsewhere
    assert day1["hazards"]["tornado"]["chance_within_25_miles_pct"] == 5
    assert day1["hazards"]["tornado"]["intensity"] == ["Significant"]
    assert day1["hazards"]["wind"]["chance_within_25_miles_pct"] == 15
    assert day1["hazards"]["hail"]["chance_within_25_miles_pct"] == 0
    assert day2["category"] == "NONE" and day3["category"] == "NONE"


@pytest.mark.parametrize(("out", "days", "replaced"), [
    ((15, 16, 17), [(1, "SLGT"), (2, "ENH"), (3, "MDT")], []),
    ((16, 16, 17), [(1, "SLGT"), (3, "MDT")], [2]),  # about 1 AM Eastern: a new day 1, the rest still yesterday's
    ((16, 17, 17), [(1, "SLGT"), (2, "ENH")], [3]),  # about 2 AM: a new day 2 as well (2027-01-01: "Tomorrow" twice)
])
def test_two_outlooks_about_one_day_are_told_once_and_the_newer_one_counts(out, days, replaced):
    lon, lat = -93.6, 41.6
    here = _square(lon, lat, 1)
    outlooks = {"day1otlk_cat": _outlook(("SLGT", "Slight", here), on=out[0]),
                "day2otlk_cat": _outlook(("ENH", "Enhanced", here), on=out[1]),
                "day3otlk_cat": _outlook(("MDT", "Moderate", here), on=out[2])}

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1].replace(".nolyr.geojson", "")
        return httpx.Response(200, content=json.dumps(outlooks.get(name) or _outlook()).encode())

    http.set_transport_for_tests(httpx.MockTransport(handler))
    risk = spc.risk_at(lat, lon)
    assert [(d["day"], d["category"]) for d in risk["days"]] == days
    assert risk["replaced"] == replaced


def test_a_replaced_outlook_is_not_reported_as_unchecked(monkeypatch):
    def risk_at(lat, lon):
        return {"days": [{"day": n, "category": "NONE", "risk": "No thunderstorms", "level": 0} for n in found],
                "replaced": replaced, "notes": []}

    monkeypatch.setattr(report, "_nws_lookup", lambda place, notes: ({"tz": "America/Chicago"}, True))
    monkeypatch.setattr(report.nws, "alerts_at", lambda lat, lon: SimpleNamespace(data={"features": []}, stale=False))
    monkeypatch.setattr(report.openmeteo, "forecast", lambda *a, **k: SimpleNamespace(data={}, stale=False))
    monkeypatch.setattr(report.spc, "risk_at", risk_at)
    place = Place(name="Des Moines, IA", lat=41.6, lon=-93.6, country="US", timezone="America/Chicago")
    found, replaced = (1, 2), [3]
    assert "day 3" not in json.dumps(report.severe(place, "us", "12h")).lower()
    found, replaced = (1, 2), []  # not read at all: that is said
    assert "the day 3 SPC outlook" in json.dumps(report.severe(place, "us", "12h"))
