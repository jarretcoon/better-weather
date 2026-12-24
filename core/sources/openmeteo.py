"""Open-Meteo: worldwide forecasts and place search (free, no key; personal use)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta, timezone
from typing import Any

from .. import http, units

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
GEOCODE_ID_URL = "https://geocoding-api.open-meteo.com/v1/get"

CURRENT_VARS = (
    "temperature_2m,relative_humidity_2m,dew_point_2m,apparent_temperature,is_day,precipitation,"
    "weather_code,cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
)
HOURLY_VARS = (
    "temperature_2m,apparent_temperature,dew_point_2m,precipitation_probability,precipitation,"
    "snowfall,weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m,cape,uv_index"
)
DAILY_VARS = (
    "weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,"
    "apparent_temperature_min,precipitation_sum,snowfall_sum,precipitation_probability_max,"
    "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,sunrise,sunset,uv_index_max"
)


def _round(value: float, places: int = 2) -> float:
    return round(float(value), places)


def local_times(data: Any) -> Any:
    """Open-Meteo writes every time of an answer with ONE offset (utc_offset_seconds: the zone's offset today),
    whatever the date, so past a DST change its "local" times are an hour off. Rewritten here to the zone's own clock
    in the same shape; only the second 1 AM of a fall-back night keeps its offset, so it isn't read as the first."""
    if not isinstance(data, dict) or not data.get("timezone") or data.get("utc_offset_seconds") is None:
        return data
    offset = int(data["utc_offset_seconds"])
    zone = units.zone(str(data["timezone"]), offset)
    sent = timezone(timedelta(seconds=offset))

    def local(stamp: Any) -> Any:
        dt = units.parse_time(stamp)
        if dt is None or dt.tzinfo is not None or "T" not in stamp:  # a plain date stays as it is
            return stamp
        there = dt.replace(tzinfo=sent).astimezone(zone)
        return (there if there.fold else there.replace(tzinfo=None)).isoformat(timespec="minutes")

    out = dict(data)
    for name in ("current", "minutely_15", "hourly", "daily"):
        block = out.get(name)
        if isinstance(block, dict):
            out[name] = block | {key: [local(v) for v in value] if isinstance(value, list) else local(value)
                                 for key, value in block.items() if key in ("time", "sunrise", "sunset")}
    return out


_BEHIND = {"precipitation", "rain", "showers", "snowfall", "precipitation_probability", "wind_gusts_10m", "uv_index"}


def from_each_time(block: dict[str, Any]) -> dict[str, Any]:
    """The rows of an hourly (or 15-minute) block as the hour that STARTS at each time, the way the NWS counts and the
    cards read. Open-Meteo's rain, chance of rain, gusts and UV at 3 PM are for 2 to 3 PM, so rain showed an hour
    late; a weather code at 3 PM is the sky then, but the rain of the hour before. (After the last row: nothing.)"""
    out = dict(block)
    for key, values in block.items():
        if not isinstance(values, list) or not values:
            continue
        if key.split("_member")[0] in _BEHIND:
            out[key] = [*values[1:], None]
        elif key == "weather_code":
            falls = [(units.num(v) or 0) >= 51 for v in values] + [False]
            later = [*values[1:], None]
            out[key] = [after if after is not None and (falls[i + 1] or falls[i]) else here
                        for i, (here, after) in enumerate(zip(values, later, strict=True))]
    return out


def get_json(url: str, params: dict[str, Any], *, ttl: float, max_stale: float) -> http.Fetched:
    """http.get_json for an Open-Meteo answer with times in it: every one on the place's clock (local_times)."""
    fetched = http.get_json(url, params, ttl=ttl, max_stale=max_stale)
    return replace(fetched, data=local_times(fetched.data))


def timezone_at(lat: float, lon: float) -> str | None:
    """IANA timezone for a spot (no weather data, cached a month)."""
    data = http.get_json(FORECAST_URL, {"latitude": _round(lat), "longitude": _round(lon), "timezone": "auto",
                                        "forecast_days": 1}, ttl=30 * 24 * 3600, max_stale=365 * 24 * 3600).data
    tz = (data or {}).get("timezone") if isinstance(data, dict) else None
    return str(tz) if tz else None


def forecast(lat: float, lon: float, days: int = 7, past_days: int = 0) -> http.Fetched:
    """Current, hourly and daily data. Always fetched in metric (°C, km/h, mm) and converted
    for display, so one cached copy serves both unit settings."""
    params = {
        "latitude": _round(lat),
        "longitude": _round(lon),
        "current": CURRENT_VARS,
        "hourly": HOURLY_VARS,
        "daily": DAILY_VARS,
        "timezone": "auto",
        "forecast_days": max(1, min(int(days), 16)),
        "wind_speed_unit": "kmh",
    }
    if past_days:
        params["past_days"] = max(0, min(int(past_days), 92))
    return get_json(FORECAST_URL, params, ttl=http.TTL_MODEL, max_stale=12 * 3600)


def geocode(name: str, count: int = 10, language: str = "en") -> list[dict[str, Any]]:
    params = {"name": name, "count": count, "language": language, "format": "json"}
    fetched = http.get_json(GEOCODE_URL, params, ttl=http.TTL_GEOCODE, max_stale=60 * 24 * 3600)
    data = fetched.data or {}
    results = data.get("results") if isinstance(data, dict) else None
    return list(results or [])


def geocoded(place_id: int) -> dict[str, Any]:
    """One place of the search by its id, with its names in English."""
    params = {"id": place_id, "language": "en", "format": "json"}
    data = http.get_json(GEOCODE_ID_URL, params, ttl=http.TTL_GEOCODE, max_stale=60 * 24 * 3600).data
    return data if isinstance(data, dict) else {}


# WMO weather interpretation codes (used by Open-Meteo).
WMO_CODES: dict[int, str] = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Light freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light rain showers", 81: "Rain showers", 82: "Violent rain showers",
    85: "Light snow showers", 86: "Snow showers",
    95: "Thunderstorms", 96: "Thunderstorms with hail", 99: "Severe thunderstorms with hail",
}


def describe(code: Any) -> str | None:
    try:
        return WMO_CODES.get(int(code))
    except (TypeError, ValueError):
        return None
