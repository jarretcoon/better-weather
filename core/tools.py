"""Tool handlers. Each returns a JSON string and never raises (Hermes plugin contract)."""

from __future__ import annotations

import functools
import json
import logging
import math
import re
from collections.abc import Callable
from typing import Any

from . import cards, climate, http, insight, places, report, schemas, scorecard, settings, travel, visuals, water

logger = logging.getLogger(__name__)

Handler = Callable[..., str]
_STATE = re.compile(r"^[A-Za-z]{2}$")


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))


def _error(message: str, hint: str = "") -> str:
    out = {"error": message}
    if hint:
        out["hint"] = hint
    return _dump(out)


# What each tool takes: its schema's names, and lat/lon where it answers for a place
_TAKES = {s["name"]: set(s["parameters"]["properties"]) for s in schemas.ALL}
for _name, _names in _TAKES.items():
    if "location" in _names and _name != "weather_places":
        _names.update({"lat", "lon"})
_STAND_INS = {"place": "location", "city": "location", "latitude": "lat", "longitude": "lon"}


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _understood(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """The arguments under the names the tool knows. One it doesn't know is an error, never left out: a model asked for
    {"place": "Kiev, Ukraine"} and got home's weather (12-23). Hermes doesn't check a plugin's names."""
    takes = _TAKES[tool]
    out = {k: v for k, v in args.items() if k in takes}
    unknown = []
    for key, value in args.items():
        if key in takes or _empty(value):
            continue
        name = _STAND_INS.get(key, "")
        if name not in takes:
            unknown.append(f"'{key}'")
        elif _empty(out.get(name)):
            out[name] = value
        elif str(out[name]).strip().casefold() != str(value).strip().casefold():
            raise places.PlaceError(f"{name} is '{out[name]}' but {key} is '{value}', so nothing was looked up.",
                                    f"Call it again with {name} only.")
    if unknown:
        names = ", ".join(schemas.names(tool))
        raise places.PlaceError(f"{tool} doesn't take {' or '.join(unknown)}, so nothing was looked up.",
                                f"It takes: {names}. Call it again with those names.")
    if _empty(out.get("location")) and _empty(out.get("lat")) != _empty(out.get("lon")):
        raise places.PlaceError("A place needs both lat and lon, so nothing was looked up.",
                                "Or give location, like 'Des Moines, IA' or '41.59,-93.62'.")
    return {k: v for k, v in out.items() if k not in {"lat", "lon"} or not _empty(v)}


def safe(fn: Callable[[dict[str, Any]], dict[str, Any]]) -> Handler:
    @functools.wraps(fn)
    def wrapper(args: dict[str, Any] | None = None, **_kwargs: Any) -> str:
        try:
            return _dump(fn(_understood(fn.__name__, dict(args or {}))))
        except places.PlaceError as exc:
            return _error(str(exc), exc.hint)
        except http.FetchError as exc:
            return _error(f"Weather service unavailable: {exc}",
                          "Try again in a minute; say the data couldn't be fetched rather than guessing.")
        except Exception as exc:  # contract: tools never raise into the agent loop
            logger.exception("better-weather: %s failed", fn.__name__)
            return _error(f"{type(exc).__name__}: {exc}", "This is a bug in Better Weather.")

    return wrapper


def _whole(args: dict[str, Any], name: str, default: int) -> int:
    """A whole-number argument (7, "7", 7.0). Anything else is a plain mistake to point out, not a bug."""
    value = args.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        number = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not number.is_integer():
        raise places.PlaceError(f"{name} must be a whole number, like 3.")
    return int(number)


def _flag(args: dict[str, Any], name: str) -> bool:
    """A yes/no argument: the string "false" is False (Python's bool() would call it True)."""
    value = args.get(name)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "on"}
    return bool(value)


def _units(args: dict[str, Any]) -> str:
    value = str(args.get("units") or "").strip().lower()
    if value in {"us", "metric"}:
        return value
    return settings.current().units


def _place(args: dict[str, Any]) -> places.Place:
    return places.resolve(args.get("location"), args.get("lat"), args.get("lon"))


@safe
def weather(args: dict[str, Any]) -> dict[str, Any]:
    result = report.now(_place(args), _units(args), settings.current().clock)
    if scorecard.RUN_ON_USE:
        scorecard.update_in_background()
    return result


@safe
def weather_forecast(args: dict[str, Any]) -> dict[str, Any]:
    return report.forecast(
        _place(args), _units(args), settings.current().clock,
        days=_whole(args, "days", 7),
        hourly=_flag(args, "hourly"),
        hours=_whole(args, "hours", 24),
    )


@safe
def weather_alerts(args: dict[str, Any]) -> dict[str, Any]:
    state = str(args.get("state") or "").strip()
    if state:
        if not _STATE.match(state):
            raise places.PlaceError("state must be a two-letter US code like 'IA'.")
        return report.alerts(None, state, settings.current().clock)
    return report.alerts(_place(args), None, settings.current().clock)


@safe
def weather_severe(args: dict[str, Any]) -> dict[str, Any]:
    return report.severe(_place(args), _units(args), settings.current().clock)


@safe
def weather_places(args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "list").strip().lower()
    name = str(args.get("name") or "").strip()
    location = str(args.get("location") or "").strip()
    current = settings.current()

    if action == "list":
        return {"home": current.home or None, "saved": places.saved_places(),
                "units": current.units, "clock": current.clock}

    if action == "set_home":
        if not location:
            raise places.PlaceError("set_home needs a location.")
        place = places.resolve(location)  # check it resolves before saving
        current.set("home", location)
        return {"ok": True, "home": location, "resolved_to": place.public(),
                "note": place.note or "Saved. 'weather' with no location now means this place."}

    if action == "save":
        if not name or not location:
            raise places.PlaceError("save needs both a name and a location.")
        if name.lower() in {"home", "here"}:
            raise places.PlaceError("Use action='set_home' to change home.")
        place = places.resolve(location)
        return {"ok": True, "saved": name.lower(), "place": places.save_place(name, place)}

    if action == "remove":
        if not name:
            raise places.PlaceError("remove needs a name.")
        return {"ok": places.remove_place(name), "removed": name.lower()}

    raise places.PlaceError(f"Unknown action '{action}'.", "Use list, save, remove or set_home.")


@safe
def weather_radar(args: dict[str, Any]) -> dict[str, Any]:
    return visuals.radar(_place(args), view=str(args.get("view") or "local"), loop=_flag(args, "loop"),
                         clock=settings.current().clock)


@safe
def weather_satellite(args: dict[str, Any]) -> dict[str, Any]:
    return visuals.satellite(_place(args), kind=str(args.get("kind") or "geocolor"),
                             loop=_flag(args, "loop"), clock=settings.current().clock)


@safe
def weather_air(args: dict[str, Any]) -> dict[str, Any]:
    return cards.attach(climate.air(_place(args), settings.current().clock), cards.air_card)


@safe
def weather_history(args: dict[str, Any]) -> dict[str, Any]:
    try:
        result = climate.history(_place(args), args.get("date"), args.get("end_date"), _units(args))
    except ValueError as exc:
        raise places.PlaceError(str(exc)) from exc
    return cards.attach(result, cards.history_card)


@safe
def weather_confidence(args: dict[str, Any]) -> dict[str, Any]:
    return cards.attach(insight.confidence(_place(args), _units(args), _whole(args, "days", 7)), cards.confidence_card)


@safe
def weather_discussion(args: dict[str, Any]) -> dict[str, Any]:
    return insight.discussion(_place(args), settings.current().clock)


@safe
def weather_best_time(args: dict[str, Any]) -> dict[str, Any]:
    result = insight.best_time(_place(args), args.get("activity"), _units(args), settings.current().clock,
                               _whole(args, "days", 3))
    return cards.attach(result, cards.best_time_card)


@safe
def weather_scorecard(args: dict[str, Any]) -> dict[str, Any]:
    days = _whole(args, "days", 30)
    return cards.attach(scorecard.report(places.resolve("home"), _units(args), days), cards.scorecard_card)


@safe
def weather_travel(args: dict[str, Any]) -> dict[str, Any]:
    airport, destination = str(args.get("airport") or "").strip(), str(args.get("destination") or "").strip()
    if not airport and not destination:
        raise places.PlaceError("Give an airport code, a destination, or both.")
    s = settings.current()
    out: dict[str, Any] = {}
    try:
        if airport:
            out["airport"] = travel.airport(airport, _units(args), s.clock)
        if destination:
            out["destination"] = travel.arrival(places.resolve(destination), args.get("arrive"), _units(args), s.clock)
    except ValueError as exc:
        raise places.PlaceError(str(exc)) from exc
    return cards.attach(out, cards.travel_card)


@safe
def weather_water(args: dict[str, Any]) -> dict[str, Any]:
    return cards.attach(water.water(_place(args), _units(args), settings.current().clock), cards.water_card)


@safe
def weather_science(args: dict[str, Any]) -> dict[str, Any]:
    from . import science  # numpy loads only when someone asks for storm science

    model = str(args.get("model") or "gfs").strip().lower()
    if model not in science.MODELS:
        raise places.PlaceError("model must be 'gfs' or 'hrrr'.")
    hours_ahead = _whole(args, "hours_ahead", 0)
    result = science.sounding(_place(args), _units(args), settings.current().clock, model=model,
                              hours_ahead=hours_ahead, at_peak=_flag(args, "at_peak"))
    return cards.attach(result, cards.science_card)


TOOLS: tuple[tuple[str, Handler], ...] = (
    ("weather", weather),
    ("weather_forecast", weather_forecast),
    ("weather_alerts", weather_alerts),
    ("weather_severe", weather_severe),
    ("weather_places", weather_places),
    ("weather_radar", weather_radar),
    ("weather_satellite", weather_satellite),
    ("weather_air", weather_air),
    ("weather_history", weather_history),
    ("weather_confidence", weather_confidence),
    ("weather_discussion", weather_discussion),
    ("weather_best_time", weather_best_time),
    ("weather_scorecard", weather_scorecard),
    ("weather_travel", weather_travel),
    ("weather_water", weather_water),
    ("weather_science", weather_science),
)
