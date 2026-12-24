"""Travel weather: airport conditions (METAR), airport forecast (TAF), FAA delays and closures, and
the weather at a destination when you arrive."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from . import http, places, report, units
from .clock import now_utc
from .places import Place
from .sources import iem, nws, openmeteo

AWC = "https://aviationweather.gov/api/data"
FAA_STATUS = "https://nasstatus.faa.gov/api/airport-status-information"
CATEGORY_MEANING = {"VFR": "good flying weather", "MVFR": "marginal (lower clouds or haze)",
                    "IFR": "poor (low clouds or fog)", "LIFR": "very poor (very low clouds or thick fog)"}
_ICAO = re.compile(r"^[A-Z][A-Z0-9]{3}$")
_IATA = re.compile(r"^[A-Z0-9]{3}$")
# a METAR's name ends in its country ("Des Moines Intl, IA, US") or a US territory's own code ("…, , PR")
_US_AREAS = {"US", "PR", "GU", "VI", "AS", "MP"}


def icao_for(code: str) -> str:
    code = code.strip().upper()
    if _ICAO.match(code):
        return code
    if _IATA.match(code):
        # K + the code in the lower 48, P + it in Alaska, Hawaii and the Pacific (HNL -> PHNL), as places does
        found = places.us_airport_station(code)
        return found[0] if found else "K" + code
    raise ValueError(f"'{code}' doesn't look like an airport code (try DSM or KDSM).")


def _in_us(icao: str, metar: dict[str, Any]) -> bool:
    """A US airport, territories included: the only ones the FAA reports delays for."""
    name = str(metar.get("name") or "")
    if "," in name:
        return name.rsplit(",", 1)[1].strip().upper() in _US_AREAS
    return icao.startswith("K")


def faa_code(icao: str) -> str:
    """The FAA's own code for a US airport: KDSM -> DSM, PHNL -> HNL, PAFA -> FAI, TJSJ -> SJU, from the
    aviationweather.gov airport list; if that can't be read, a K or P code without its first letter."""
    try:
        rows = http.get_json(f"{AWC}/airport", {"ids": icao, "format": "json"}, ttl=30 * 24 * 3600,
                             max_stale=365 * 24 * 3600).data
    except http.FetchError:
        rows = None
    for row in rows if isinstance(rows, list) else []:
        if (isinstance(row, dict) and str(row.get("icaoId") or "").upper() == icao
                and str(row.get("country") or "").upper() == "US" and row.get("faaId")):
            return str(row["faaId"]).upper()
    if icao[:1] in ("K", "P"):
        return icao[1:]
    raise http.FetchError(f"{AWC}/airport", f"no FAA code found for {icao}")


def _ceiling_ft(clouds: list[dict[str, Any]], vert_vis: Any = None) -> int | None:
    bases = [units.num(c.get("base")) for c in clouds or [] if c.get("cover") in {"BKN", "OVC", "OVX"}]
    bases.append(units.num(vert_vis))  # a sky hidden by fog or snow: how far up one can see is its ceiling
    known = [b for b in bases if b is not None]
    return int(min(known)) if known else None


def _metar_vert_vis(report: dict[str, Any]) -> float | None:
    """A METAR's vertical visibility comes in hundreds of feet (VV002 -> 2) beside an OVX layer already in feet:
    only without that layer is it worth converting."""
    if any(c.get("cover") == "OVX" and c.get("base") is not None for c in report.get("clouds") or []):
        return None
    value = units.num(report.get("vertVis"))
    return None if value is None else value * 100


def _taf_vert_vis(group: dict[str, Any]) -> Any:
    """A TAF group's vertical visibility (feet), when it's its own: AWC carries the fog's into later groups that
    state ordinary clouds, which would read as fog long after it has lifted."""
    clouds = group.get("clouds") or []
    return group.get("vertVis") if not clouds or any(c.get("cover") == "OVX" for c in clouds) else None


def _category(visib: Any, ceiling: int | None) -> str | None:
    """The flight category; *ceiling* None means none. Without a visibility only a very low ceiling settles it."""
    vis = units.num(str(visib).rstrip("+")) if visib is not None else None
    ceil = 99999 if ceiling is None else ceiling
    if ceil < 500 or (vis is not None and vis < 1):
        return "LIFR"
    if vis is None:
        return None
    if ceil < 1000 or vis < 3:
        return "IFR"
    if ceil <= 3000 or vis <= 5:
        return "MVFR"
    return "VFR"


_CATEGORIES = ("VFR", "MVFR", "IFR", "LIFR")  # best to worst
_PASSING = ("TEMPO", "PROB")  # TAF groups that state only what changes for a while


def _states_sky(group: dict[str, Any]) -> bool:
    return bool(group.get("clouds")) or _taf_vert_vis(group) is not None


def _merged_category(group: dict[str, Any], base: dict[str, Any]) -> str | None:
    """*group*'s category, with what it doesn't state taken from *base*; None when neither says enough."""
    vis = group.get("visib") if group.get("visib") not in (None, "") else base.get("visib")
    sky = group if _states_sky(group) else base
    cat = _category(vis, _ceiling_ft(sky.get("clouds") or [], _taf_vert_vis(sky)))
    return cat if cat == "LIFR" or _states_sky(sky) else None  # an unstated sky isn't a clear one


def _taf_category(group: dict[str, Any], prevailing: list[dict[str, Any]]) -> str | None:
    """A TEMPO or PROB group leaves out what stays as it is: that comes from the prevailing forecast over the same
    hours, the worst of it when that changes meanwhile."""
    if group.get("fcstChange") not in _PASSING:
        return _merged_category(group, group)
    start, end = group.get("timeFrom") or 0, group.get("timeTo") or float("inf")
    bases = []
    for i, base in enumerate(prevailing):
        after = prevailing[i + 1] if i + 1 < len(prevailing) else None
        # each holds until the next has taken over (a BECMG has when its change is complete: timeBec)
        until = (after.get("timeBec") or after.get("timeFrom")) if after else base.get("timeTo")
        if (base.get("timeFrom") or 0) < end and (until or float("inf")) > start:
            bases.append(base)
    found = [_merged_category(group, base) for base in bases or [{}]]
    if "LIFR" in found:
        return "LIFR"
    if None in found:
        return None
    return max((c for c in found if c), key=_CATEGORIES.index)


def _wind(wdir: Any, wspd: Any, wgst: Any) -> str | None:
    speed = units.num(wspd)
    if speed is None:
        return None
    if speed == 0:
        return "calm"
    direction = "variable" if str(wdir).upper() == "VRB" else f"{units.compass(wdir) or wdir}"
    text = f"{direction} {round(speed)} kt"
    gust = units.num(wgst)
    return text + (f", gusts {round(gust)} kt" if gust else "")


def airport(code: str, units_: str, clock: str) -> dict[str, Any]:
    icao = icao_for(code)
    metar = http.get_json(f"{AWC}/metar", {"ids": icao, "format": "json"}, ttl=5 * 60, max_stale=3 * 3600)
    rows = metar.data if isinstance(metar.data, list) else []
    if not rows:
        guessed = icao != code.strip().upper()
        hint = ("Try the airport's 4-letter ICAO code, e.g. EGLL (Heathrow), CYYZ (Toronto), PAFA (Fairbanks), "
                "TJSJ (San Juan)." if guessed
                else "Check the code, or ask for weather at the city instead.")
        return {"airport": icao, "error": f"No current report for {icao}.", "hint": hint}
    m = rows[0]
    observed = datetime.fromtimestamp(int(m["obsTime"]), UTC) if m.get("obsTime") else None
    tz = units.zone(_airport_zone(icao, m.get("lat"), m.get("lon")))
    now = now_utc().astimezone(tz)
    ceiling = _ceiling_ft(m.get("clouds") or [], _metar_vert_vis(m))
    cat = m.get("fltCat") or _category(m.get("visib"), ceiling)
    result: dict[str, Any] = {
        "airport": f"{icao} ({m.get('name') or ''})".replace(" ()", ""),
        "now": {k: v for k, v in {
            "observed": units.day_clock(observed.astimezone(tz), clock, now) if observed else None,
            "flight_category": f"{cat}: {CATEGORY_MEANING.get(cat, '')}".rstrip(": ") if cat else None,
            "temp": units.temp(m.get("temp"), units_),
            "wind": _wind(m.get("wdir"), m.get("wspd"), m.get("wgst")),
            "visibility_mi": m.get("visib"),
            "ceiling_ft": ceiling,
            "weather": m.get("wxString"),
            "raw": m.get("rawOb"),
        }.items() if v is not None},
        "source": "aviationweather.gov (METAR/TAF)",
    }
    try:
        result["forecast"] = _taf(icao, tz, clock, now)
    except http.FetchError as exc:
        result["notes"] = [f"Airport forecast unavailable ({exc})"]
    if not _in_us(icao, m):  # the FAA has no say at Heathrow: no "no delays" there
        result.setdefault("notes", []).append("FAA delays and closures are for US airports only.")
        return result
    result["source"] += ", FAA NAS status"
    try:
        status = faa_status(faa_code(icao), tz, clock)
        result["faa_status"] = status or "No delays or closures reported"
    except http.FetchError as exc:
        result.setdefault("notes", []).append(f"FAA status unavailable ({exc})")
    return result


def _airport_zone(icao: str, lat: Any, lon: Any) -> str | None:
    try:
        name = (nws.station_info(icao) or {}).get("timezone")
        if name:
            return str(name)
    except http.FetchError:
        pass
    la, lo = units.num(lat), units.num(lon)
    if la is None or lo is None:
        return None
    try:
        return openmeteo.timezone_at(la, lo)
    except http.FetchError:
        return None


def _taf(icao: str, tz: Any, clock: str, now: datetime) -> list[dict[str, Any]]:
    fetched = http.get_json(f"{AWC}/taf", {"ids": icao, "format": "json"}, ttl=20 * 60, max_stale=6 * 3600)
    rows = fetched.data if isinstance(fetched.data, list) else []
    if not rows:
        return []
    periods = []
    groups = rows[0].get("fcsts") or []
    prevailing = [g for g in groups if g.get("fcstChange") not in _PASSING]
    for f in groups:
        start = datetime.fromtimestamp(int(f["timeFrom"]), UTC).astimezone(tz) if f.get("timeFrom") else None
        end = datetime.fromtimestamp(int(f["timeTo"]), UTC).astimezone(tz) if f.get("timeTo") else None
        if end is not None and end < now:
            continue
        ceiling = _ceiling_ft(f.get("clouds") or [], _taf_vert_vis(f))
        periods.append({k: v for k, v in {
            "from": ("now" if start <= now else units.day_clock(start, clock, now)) if start else None,
            "to": units.day_clock(end, clock, now) if end else None,
            "type": {"FM": None, "TEMPO": "temporarily", "BECMG": "becoming", "PROB": "possibly"}.get(
                str(f.get("fcstChange") or "FM"), f.get("fcstChange")),
            "chance_pct": f.get("probability"),
            "flight_category": _taf_category(f, prevailing),
            "wind": _wind(f.get("wdir"), f.get("wspd"), f.get("wgst")),
            "visibility_mi": None if f.get("visib") == "" else f.get("visib"),
            "ceiling_ft": ceiling,
            "weather": f.get("wxString"),
        }.items() if v is not None})
    return periods[:8]


_CLOSED_TO = re.compile(r"\bCLSD TO (.+?)(?= EXC\b| CTC\b| \d{10}-|$)")
_DAILY = re.compile(r"\bDLY (\d{2})(\d{2})-(\d{2})(\d{2})\b")
_EVERYONE = re.compile(r"\b(ALL|ACR|AIR CARRIERS?|(?<!NON )(?<!NON-)SKED|SCHEDULED)\b")


def _closure(reason: str, reopens: str, tz: tzinfo, clock: str) -> dict[str, str]:
    """An airport closure notice ("!SNA 12/050 SNA AD AP CLSD DLY 0700-1415 …", times in UTC) in plain words: "closed"
    says when, "only" says to whom when airline flights aren't meant."""
    to = _CLOSED_TO.search(reason)
    if to and not _EVERYONE.search(to[1]):
        private = re.search(r"\b(GA|NON SKED|TRANSIENT|PVT)\b", to[1])
        return {"only": "some private planes" if private else f"some aircraft ({to[1]})"}
    now = now_utc()
    bits = []
    if daily := _DAILY.search(reason):
        start, end = (now.replace(hour=int(daily[i]) % 24, minute=int(daily[i + 1]), second=0, microsecond=0)
                      .astimezone(tz) for i in (1, 3))
        bits.append(f"every day {units.clock(start, clock)} to {units.clock(end, clock)}")
    try:
        end = datetime.strptime(f"{now.year} {reopens}", "%Y %b %d at %H:%M UTC.").replace(tzinfo=UTC)
        end = end.replace(year=now.year + 1) if end < now - timedelta(days=2) else end
        bits.append(f"until {units.day_clock(end.astimezone(tz), clock, now.astimezone(tz))}")
    except ValueError:
        pass
    return {"closed": ", ".join(bits) or "no reopening time given"}


def faa_status(code: str, tz: tzinfo = UTC, clock: str = "12h") -> list[dict[str, Any]]:
    """Delays, ground stops and closures the FAA lists for one airport (3-letter code)."""
    data = _faa_xml()
    root = ET.fromstring(data)
    out = []
    for delay_type in root.iter("Delay_type"):
        kind = (delay_type.findtext("Name") or "").strip()
        for el in delay_type.iter():
            if el.findtext("ARPT", "").strip().upper() != code.upper():
                continue
            fields = {child.tag: " ".join((child.text or "").split()) for child in el if (child.text or "").strip()}
            for child in el:
                for sub in child:
                    text = (sub.text or "").strip()
                    if text:
                        fields[f"{child.tag}_{sub.tag}".replace("Arrival_Departure_", "")] = text
            fields.pop("ARPT", None)
            if "CLSD" in fields.get("Reason", ""):
                fields |= _closure(fields["Reason"], fields.get("Reopen", ""), tz, clock)
            out.append({"type": kind, **fields})
    return out


_faa_cache: dict[str, Any] = {"at": 0.0, "body": b""}


def _faa_xml() -> bytes:
    if time.time() - _faa_cache["at"] < 5 * 60 and _faa_cache["body"]:
        return _faa_cache["body"]
    body, _ = http.download(FAA_STATUS)
    if not body.lstrip().startswith(b"<"):
        raise http.FetchError(FAA_STATUS, "unexpected response")
    _faa_cache.update(at=time.time(), body=body)
    return body


# --- destination on arrival ---------------------------------------------------------------------

def arrival(place: Place, arrive: str | None, units_: str, clock: str) -> dict[str, Any]:
    data = openmeteo.forecast(place.lat, place.lon, 7).data or {}
    tz = units.zone(data.get("timezone"), data.get("utc_offset_seconds"))
    now = now_utc().astimezone(tz)
    when = _parse_arrival(arrive, tz, now)
    if when < now - timedelta(hours=1):
        return {"place": place.public(), "error": "That arrival time has already passed.",
                "hint": "Give the arrival as YYYY-MM-DDTHH:MM, local time at the destination."}
    hourly = openmeteo.from_each_time(data.get("hourly") or {})
    best: tuple[float, int] | None = None
    for i, stamp in enumerate(hourly.get("time") or []):
        dt = units.parse_time(stamp)
        if dt is None:
            continue
        gap = abs((units.in_zone(dt, tz) + timedelta(minutes=29) - when).total_seconds())   # the hour it's in
        if best is None or gap < best[0]:
            best = (gap, i)
    if best is None or best[0] > 3 * 3600:
        return {"place": place.public(), "error": "That arrival time is beyond the 7-day forecast."}
    i = best[1]

    def pick(key: str) -> Any:
        values = hourly.get(key) or []
        return values[i] if i < len(values) else None

    result: dict[str, Any] = {
        "place": place.public(),
        # the day by name: "tomorrow" there can be today or the day after here
        "arriving": f"{when:%a} {when:%b} {when.day}, {units.clock(when, clock)}",
        "expected": {k: v for k, v in {
            "temp": units.temp(pick("temperature_2m"), units_),
            "feels_like": units.temp(pick("apparent_temperature"), units_),
            "sky": openmeteo.describe(pick("weather_code")),
            "precip_chance_pct": pick("precipitation_probability"),
            "wind": units.wind(pick("wind_direction_10m"), pick("wind_speed_10m"), pick("wind_gusts_10m"), units_),
        }.items() if v is not None},
        "source": "Open-Meteo hourly forecast",
    }
    try:
        found = report.alerts(place, None, clock)   # with their times, and Canada's and Europe's too
    except http.FetchError:
        result["notes"] = ["⚠️ Couldn't check alerts at the destination"]
        return result
    listed = [{k: a[k] for k in ("event", "starts", "ends", "upcoming", "life_threatening", "level") if a.get(k)}
              for a in found.get("alerts") or []]
    for a in listed:
        if not a.get("upcoming"):
            a.pop("starts", None)
    if listed or str(found.get("card")).startswith("✅"):   # an empty list that wasn't really checked is left out
        result["alerts_there"] = listed
    notes = [n for n in found.get("notes") or [] if n.startswith("⚠️") or n == iem.LIMITS]
    if notes:
        result["notes"] = notes
    return result


def _parse_arrival(text: str | None, tz: Any, now: datetime) -> datetime:
    if not text:
        return now
    dt = units.parse_time(str(text).strip())
    if dt is None:
        raise ValueError("Give the arrival time as YYYY-MM-DDTHH:MM (local time at the destination).")
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
