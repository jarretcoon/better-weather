"""12-30: NOAA's climate records took 5 to 30 seconds and past weather took them one after another, 36 s in all."""

import threading
import time

import httpx
import pytest
from better_weather.core import cards, climate, http
from better_weather.core.sources import acis
from test_climate import _history_transport, _place

DAY = [["2026-11-10", "65", "39", "0.25", "T", "51", "32"]]
YEARS = [["1950-11-10", "75", "10"], ["1991-11-10", "60", "-2"]]
MODEL = {"time": ["2026-11-10"], "temperature_2m_max": [17.8], "temperature_2m_min": [3.9],
         "precipitation_sum": [5.0], "snowfall_sum": [0.0]}


@pytest.fixture
def slow(monkeypatch):
    """Serve the usual answers, but hold the ACIS requests that match until the test ends."""
    gate, asked = threading.Event(), []
    monkeypatch.setattr(climate, "STATION_WAIT_S", 0.3)
    monkeypatch.setattr(climate, "RECORDS_WAIT_S", 0.2)

    def use(hold):
        inner = _history_transport(DAY, YEARS, MODEL)

        def handler(request):
            if "rcc-acis" in str(request.url):
                asked.append(str(request.url))
                if hold(str(request.url)):
                    gate.wait(5)
            return inner.handle_request(request)

        http.set_transport_for_tests(httpx.MockTransport(handler))
        return asked

    yield use, gate
    gate.set()


def test_slow_records_dont_hold_up_the_day(slow):
    use, gate = slow
    use(lambda url: "1850" in url)
    t = time.monotonic()
    r = climate.history(_place(), "2026-11-10", None, "us")
    assert time.monotonic() - t < 1.5
    assert r["days"][0]["high"] == 65 and "estimated" not in r["days"][0]
    assert r["normals_and_records"] == {"normal_high": 51, "normal_low": 32, "high_vs_normal": 14}
    assert r["later"] == ["records"] and r["notes"] == [climate.SLOW_RECORDS]
    gate.set()  # it was left to finish: the next one has them
    for _ in range(50):
        r = climate.history(_place(), "2026-11-10", None, "us")
        if "later" not in r:
            break
        time.sleep(0.02)
    assert r["normals_and_records"]["record_high"] == "75° in 1950" and "notes" not in r


@pytest.mark.parametrize("what", ['"maxt"', '"pcpn"', "rcc-acis"])
def test_a_slow_station_gives_marked_estimates_and_says_so(slow, what):
    from urllib.parse import unquote
    use, _ = slow
    use(lambda url: what in unquote(url).replace("%22", '"'))
    t = time.monotonic()
    r = climate.history(_place(), "2026-11-10", None, "us")
    assert time.monotonic() - t < 1.5
    assert r["days"][0]["estimated"] is True and r["days"][0]["high"] == 64
    assert r["later"][0] == "station" and climate.SLOW_STATION in r["notes"]
    assert not any("only available for US" in n for n in r["notes"])
    assert "about" in cards.history_card(r)


def test_when_noaa_doesnt_answer_its_asked_once_not_six_times():
    asked = []
    inner = _history_transport(DAY, YEARS, MODEL)

    def handler(request):
        if "rcc-acis" in str(request.url):
            asked.append(str(request.url))
            raise httpx.ReadTimeout("slow", request=request)
        return inner.handle_request(request)

    http.set_transport_for_tests(httpx.MockTransport(handler))
    r = climate.history(_place(), "2026-11-10", None, "us")
    assert len(asked) == http.INTERACTIVE_ATTEMPTS and len(set(asked)) == 1
    assert r["days"][0]["estimated"] is True and r["later"] == ["station"]


def test_a_station_noaa_doesnt_know_still_tries_the_next(monkeypatch):
    from datetime import date

    def call(params, ttl):
        if params["sid"] != "DSM":
            raise http.FetchError(acis.BASE, "no data available")
        return {"meta": {"name": "Des Moines"}, "data": [["2026-11-08", "50"]]}

    monkeypatch.setattr(acis, "_call", call)
    assert acis.station_for(["KXYZ", "KDSM"], date(2026, 11, 10)) == ("DSM", "Des Moines")


def test_everything_in_time_leaves_no_trace():
    http.set_transport_for_tests(_history_transport(DAY, YEARS, MODEL))
    r = climate.history(_place(), "2026-11-10", None, "us")
    assert "later" not in r and "notes" not in r
