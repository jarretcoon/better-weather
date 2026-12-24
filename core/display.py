"""Chat-ready weather cards: short lines, emoji, **bold** labels, no tables.

Built for Telegram (standard and rich messages both keep single line breaks, bold and emoji; tables get
flattened in standard ones) and reads just as well in the Desktop app and terminal. The agent is told to
send these as-is. This module has the everyday cards (now, forecast, alerts); cards.py has the rest.

One look for all of them: "**Place** · what this is" first, warnings right under it, then the numbers. 💧 is
humidity, ☔ and ❄️ are the chance of rain and snow."""

from __future__ import annotations

import re
from typing import Any

_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    # (words in the description, day icon, night icon) — first match wins, most severe first
    (("tornado",), "🌪️", "🌪️"),
    (("freezing fog",), "🌫️", "🌫️"),
    (("thunder", "t-storm", "tstorm"), "⛈️", "⛈️"),
    (("freezing", "sleet", "ice", "wintry"), "🧊", "🧊"),
    (("snow", "flurr", "blizzard"), "🌨️", "🌨️"),
    (("rain", "shower", "drizzle"), "🌧️", "🌧️"),
    (("fog", "haze", "smoke", "mist", "dust"), "🌫️", "🌫️"),
    (("partly",), "⛅", "☁️"),   # before "cloudy": it's in "partly cloudy" too
    (("overcast", "mostly cloudy", "cloudy"), "☁️", "☁️"),
    (("mostly sunny", "mostly clear", "few clouds", "fair"), "🌤️", "🌙"),
    (("sunny", "clear"), "☀️", "🌙"),
    (("wind", "breez", "blustery"), "💨", "💨"),
)


def icon(text: Any, is_day: bool = True) -> str:
    lowered = str(text or "").lower()
    for words, day, night in _RULES:
        if any(w in lowered for w in words):
            return day if is_day else night
    return "🌡️"


def _deg(value: Any) -> str:
    return "–" if value is None else f"{value}°"


def _num_temp(text: Any) -> str:
    """'41°F' -> '41°' for compact lines."""
    s = str(text or "")
    return s[:-1] if s.endswith(("°F", "°C")) else s


_SNOWY = ("snow", "flurr", "blizzard", "sleet", "wintry")


def _falls(sky: Any) -> str:
    """The emoji for a chance: ❄️ when snow is what's coming (first, when rain is named too), else ☔."""
    lowered = str(sky or "").lower()
    snow = min((lowered.find(w) for w in _SNOWY if w in lowered), default=-1)
    rain = min((lowered.find(w) for w in ("rain", "shower", "drizzle", "storm") if w in lowered), default=-1)
    return "❄️" if snow >= 0 and (rain < 0 or snow < rain) else "☔"


def _chance(pct: Any, sky: Any = None) -> str:
    try:
        value = round(float(pct))
    except (TypeError, ValueError):
        return ""
    return f" · {_falls(sky)} {value}%" if value >= 20 else ""


def words(sky: Any) -> str:
    """The NWS's Title Case as a person writes it: 'Chance Rain then Mostly Cloudy' -> 'Chance rain, then mostly
    cloudy'."""
    text = " ".join(str(sky or "").split())
    if not text:
        return "–"
    lowered = text.lower().replace(" then ", ", then ").replace("t-storm", "T-storm")
    return lowered[0].upper() + lowered[1:]


def _days_once(labels: list[Any]) -> list[str]:
    """Clock labels in a row, each day named only where it starts: '11 PM', 'tomorrow 1 AM', '3 AM', '5 AM'."""
    out, last = [], ""
    for label in labels:
        day, at = _day_and_clock(str(label or ""))
        out.append(at if day == last else str(label or ""))
        last = day
    return out


def _day_and_clock(text: str) -> tuple[str, str]:
    """'tomorrow 3 AM' -> ('tomorrow', '3 AM'); '15:00' -> ('', '15:00')."""
    parts = text.split()
    n = 2 if parts and parts[-1] in ("AM", "PM") else 1
    return " ".join(parts[:-n]), " ".join(parts[-n:])


def _when(a: dict[str, Any]) -> str:
    """' until 8 AM', or for an alert that hasn't started yet ' from tomorrow 3 AM to 8 AM'."""
    end = a.get("until") or a.get("ends")
    start = a.get("starts") if a.get("upcoming") else None
    if not start:
        return f" until {end}" if end else ""
    if not end:
        return f" from {start}"
    start_day = _day_and_clock(str(start))[0]
    end_day, end_clock = _day_and_clock(str(end))
    return f" from {start} to {end_clock if start_day and start_day == end_day else end}"


_WHAT = re.compile(r"(?:\* ?WHAT|\bHAZARD)\.\.\.(.+?)(?=\n\s*\n|\s\* ?[A-Z]{4,}|\n ?[A-Z]{4,}\.\.\.|$)", re.S)
_IMPACT = re.compile(r"\* ?IMPACTS?\.\.\.(.+?)(?=\n\s*\n|\n\* |$)", re.S)


def _sentences(text: str, limit: int) -> str:
    """*text* on one line, cut after a whole sentence when one ends within *limit*."""
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    ends = [m.end() for m in re.finditer(r"[.!?](?= )", flat) if m.end() <= limit]
    return flat[:ends[-1]] if ends else _flat(flat, limit)


def expected(description: Any, limit: int = 200) -> str | None:
    """What an NWS alert says to expect, from the WHAT (or a storm warning's HAZARD) part of its text: 'Heavy snow
    expected. Total snow accumulations between 3 and 6 inches.' None when its text has no such part."""
    m = _WHAT.search(str(description or ""))
    return _sentences(m.group(1), limit) if m else None


def _mark(a: dict[str, Any]) -> str:
    """🚨 for a threat to life; Europe's warnings in their own color; else ⚠️."""
    if a.get("life_threatening"):
        return "🚨"
    return {"red": "🔴", "orange": "🟠", "yellow": "🟡"}.get(str(a.get("level")), "⚠️")


def _alert_lines(alerts: list[dict[str, Any]], what: bool = True) -> list[str]:
    lines = []
    for i, a in enumerate(alerts[:4]):
        lines.append(f"{_mark(a)} **{a.get('event')}**{_when(a)}")
        if what and i < 2 and a.get("what"):
            lines.append(f"   {a['what']}")
    if len(alerts) > 4:
        lines.append(f"…and {len(alerts) - 4} more")
    return lines


def now_card(r: dict[str, Any]) -> str:
    c = r.get("current") or {}
    is_night = r.get("_daylight") is False
    head = f"**{r['place']['name']}** · {r.get('as_of', '')}"
    alerts = r.get("alerts") or []
    # an active warning is the first thing to read, not something under the forecast
    lines = [head, *_alert_lines(alerts), ""] if alerts else [head]
    if c:
        temp = c.get("temp") or "–"
        feels = c.get("feels_like")
        feels_txt = f" · feels {_num_temp(feels)}" if feels and feels != temp else ""
        sky = str(c.get("sky") or "").lower()
        source = r.get("_reading_from")  # "KDSM 12 min ago" / "model estimate"; nothing for a station next door
        lines.append(f"{icon(c.get('sky'), not is_night)} **{temp}**" + (f" {sky}" if sky else "") + feels_txt
                     + (f" · {source}" if source else ""))
        bits = []
        if c.get("wind"):
            bits.append(f"💨 {c['wind']}")
        if c.get("humidity_pct") is not None:
            bits.append(f"💧 {c['humidity_pct']}% humidity")
        if bits:
            lines.append(" · ".join(bits))
    hours = (r.get("_next_hours") or [])[1::2][:4]
    if hours:
        lines.append("⏱️ " + " · ".join(
            f"{at} {icon(h.get('sky'), h.get('_day', True))} {_deg(h.get('temp'))}"
            + _chance(h.get("precip_chance_pct"), h.get("sky")).replace(" · ", " ")
            for at, h in zip(_days_once([h.get("time") for h in hours]), hours, strict=True)))
    periods = (r.get("forecast") or [])[:2]
    if periods:
        lines.append("")
        for p in periods:
            if "name" in p:
                day = p.get("high_or_low") == "high"
                lines.append(f"**{p['name']}** {icon(p.get('sky'), day)} {_deg(p.get('temp'))} "
                             f"{'high' if day else 'low'} · {words(p.get('sky'))}"
                             f"{_chance(p.get('precip_chance_pct'), p.get('sky'))}")
                lines.extend(_extra_line(_extras(p)))
            else:
                lines.append(f"**{p.get('day')}** {icon(p.get('sky'))} {_deg(p.get('high'))} / {_deg(p.get('low'))} · "
                             f"{words(p.get('sky'))}{_chance(p.get('precip_chance_pct'), p.get('sky'))}")
    warnings = [n for n in r.get("notes") or [] if n.startswith("⚠️")]
    lines.append("")
    if alerts:
        pass   # already at the top
    elif r.get("_alerts_checked", True):
        lines.append("✅ No alerts")
    elif not warnings:
        warnings = ["⚠️ Alerts weren't checked here"]
    lines.extend(warnings)
    sky = r.get("_sky")
    if sky:
        lines.extend(sky_lines(sky))
    else:
        sun = r.get("_sun") or r.get("sun") or {}
        if sun.get("sunrise") and sun.get("sunset"):
            lines.append(f"🌅 Sunrise {sun['sunrise']} · 🌇 Sunset {sun['sunset']}")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _moon_label(moon: dict[str, Any]) -> str:
    name = str(moon.get("phase") or "Moon")
    name = name if name.lower().endswith("moon") else f"{name} moon"
    lit = moon.get("lit_pct")
    # a new moon can't be seen: no "0% lit", no rise or set
    return f"{moon.get('emoji', '🌙')} {name}" + (f" · {lit}% lit" if isinstance(lit, int) and lit >= 2 else "")


def sky_lines(sky: dict[str, Any]) -> list[str]:
    """Sun by day, moon by night, each emoji with its words: people don't know what a tiny 🌇 means."""
    moon = sky.get("moon") or {}
    visible = (moon.get("lit_pct") or 0) >= 2
    if moon.get("up"):
        status = f"up now, sets {moon['sets']}" if moon.get("sets") else "up all day"
    else:
        status = f"rises {moon['rises']}" if moon.get("rises") else "down all day"
    moon_line = _moon_label(moon) + (f" · {status}" if visible else "")
    if sky.get("mode") == "sun":
        return ["☀️ Sun up all day" if sky.get("sun_all_day")
                else f"🌅 Sunrise {sky.get('sunrise')} · 🌇 Sunset {sky.get('sunset')}", moon_line]
    lines = [moon_line]
    tail = []
    if sky.get("next_sunrise"):
        tail.append(f"🌅 Sunrise {sky['next_sunrise']}")
    nxt = moon.get("next") or {}
    if nxt.get("date") and nxt.get("phase") != moon.get("phase"):
        tail.append(f"{nxt.get('emoji')} {nxt.get('phase')} {nxt['date']}")
    if tail:
        lines.append(" · ".join(tail))
    return lines


_SNOW = re.compile(r"[Nn]ew snow accumulation of (.+?) possible")
_ICE = re.compile(r"[Nn]ew ice accumulation of (.+?) possible")
_RAIN = re.compile(r"[Nn]ew rainfall amounts (?:of )?(.+?) possible")
_GUST = re.compile(r"gusts as high as (\d+) (mph|km/h)")
GUSTY = {"mph": 35, "km/h": 55}


def _extras(p: dict[str, Any]) -> list[str]:
    """What the NWS's sentence for a period adds that people plan around: how much snow or ice, soaking rain, strong
    gusts. Traces and ordinary breezes are left out."""
    text = str(p.get("detail") or "")
    out = []
    snow, ice, rain, gust = (rx.search(text) for rx in (_SNOW, _ICE, _RAIN, _GUST))
    if snow and "half" not in snow.group(1):
        out.append(f"❄️ {snow.group(1).replace('less than one', 'under 1')} of snow")
    if ice:
        out.append(f"🧊 {ice.group(1)} of ice")
    if rain and not re.search(r"less than|(?:tenth|quarter|half|quarters)s? of an inch$|half an inch$", rain.group(1)):
        out.append(f"☔ {rain.group(1)} of rain")
    if gust and int(gust.group(1)) >= GUSTY[gust.group(2)]:
        out.append(f"💨 gusts to {gust.group(1)} {gust.group(2)}")
    return out


def _extra_line(extras: list[str]) -> list[str]:
    return ["   " + " · ".join(extras)] if extras else []


def _daily_from_periods(periods: list[dict[str, Any]]) -> list[str]:
    """Pair NWS day/night periods into one entry per day: 'Mon 🌤️ 54° / 35° · Mostly sunny', a line under it for
    snow amounts and strong gusts, and one for the night when that is when the weather comes."""
    lines: list[str] = []
    i = 0
    while i < len(periods):
        p = periods[i]
        is_day = p.get("high_or_low") == "high"
        if not is_day:  # a leading night ("Tonight", "Overnight")
            lines.append(f"**{p['name']}** {icon(p.get('sky'), False)} low {_deg(p.get('temp'))} · "
                         f"{words(p.get('sky'))}{_chance(p.get('precip_chance_pct'), p.get('sky'))}")
            lines.extend(_extra_line(_extras(p)))
            i += 1
            continue
        night = periods[i + 1] if i + 1 < len(periods) and periods[i + 1].get("high_or_low") == "low" else None
        name = str(p.get("name") or "")
        short = name if name in {"Today", "This Afternoon"} else (p.get("_dow") or name[:3])
        day_pop = p.get("precip_chance_pct") or 0
        night_pop = (night or {}).get("precip_chance_pct") or 0
        night_extras = _extras(night) if night else []
        # rain or snow that waits for the night gets its own line: "Tue: mostly sunny · 100%" says it of the day
        own_night = night is not None and bool(night_extras or (night_pop >= 30 and night_pop - day_pop >= 20))
        # a day without its night (the last one, when the list began with "Tonight"): its high alone, no "/ –"
        temps = f"{_deg(p.get('temp'))} / {_deg(night.get('temp'))}" if night else f"{_deg(p.get('temp'))} high"
        if own_night or night_pop <= day_pop or night is None:
            chance = _chance(day_pop, p.get("sky"))
        else:
            chance = _chance(night_pop, night.get("sky"))
        lines.append(f"**{short}** {icon(p.get('sky'))} {temps} · {words(p.get('sky'))}{chance}")
        lines.extend(_extra_line(_extras(p)))
        if own_night and night is not None:
            tail = "".join(f" · {e}" for e in night_extras)
            lines.append(f"   🌙 Night: {words(night.get('sky')).lower()}{_chance(night_pop, night.get('sky'))}{tail}")
        i += 2 if night else 1
    return lines


def _unit_tag(r: dict[str, Any]) -> str:
    """' · °C' on a metric card: its compact temperatures carry no unit of their own, so a bare '11° / 9°' for Paris
    would read as Fahrenheit. (US cards stay as they were.)"""
    return " · °C" if r.get("units") == "metric" else ""


def forecast_card(r: dict[str, Any]) -> str:
    name = r["place"]["name"]
    tag = _unit_tag(r)
    alerts = _alert_lines(r.get("alerts") or [], what=False)
    warnings = [n for n in r.get("notes") or [] if n.startswith("⚠️")]
    if r.get("hours"):
        rows = r["hours"]
        # every row from first to last, so the rows span the hours the header names (18 lines at most)
        stride = 1 if len(rows) <= 12 else 2 if len(rows) <= 24 else 3 if len(rows) <= 54 else 4
        lines = [f"**{name}** · next {len(rows)} hours{tag}", *alerts, *([""] if alerts else [])]
        last_day, last_sky = "", None
        for h in rows[::stride]:
            up = h["_day"] if isinstance(h.get("_day"), bool) else _daytime(h.get("time"))
            day, at = _day_and_clock(str(h.get("time") or ""))
            if day != last_day:
                lines += ["", f"**{day[:1].upper()}{day[1:]}**"]
                last_day = day
            sky = words(h.get("sky"))
            lines.append(f"{at} {icon(h.get('sky'), up)} {_deg(h.get('temp'))}"
                         + (f" · {sky}" if sky != last_sky and sky != "–" else "")   # said once, until it changes
                         + _chance(h.get("precip_chance_pct"), h.get("sky")))
            last_sky = sky
        return "\n".join([*lines, *warnings])
    lines = [f"**{name}** · forecast{tag}", *alerts, *([""] if alerts else [])]
    if r.get("periods"):
        lines.extend(_daily_from_periods(r["periods"]))
    for d in (r.get("days") or []) + (r.get("extended_days") or []):
        chance = _chance(d.get("precip_chance_pct"), d.get("sky"))
        snow = "" if not d.get("snow") else f", {d['snow']}" if "❄️" in chance else f" · ❄️ {d['snow']}"
        lines.append(f"**{str(d.get('day'))[:3]} {str(d.get('day'))[-2:].strip()}** {icon(d.get('sky'))} "
                     f"{_deg(d.get('high'))} / {_deg(d.get('low'))} · {words(d.get('sky'))}"
                     f"{chance}{snow}")
    return "\n".join([*lines, *warnings])


def _daytime(label: Any) -> bool:
    text = str(label or "")
    try:
        hour = int(text.split()[-2].split(":")[0]) if text.split()[-1] in {"AM", "PM"} else int(text.split()[-1][:2])
    except (ValueError, IndexError):
        return True
    if text.endswith("AM"):
        return 7 <= (hour % 12) <= 11
    if text.endswith("PM"):
        return (hour % 12) <= 5
    return 7 <= hour <= 17


def strip_private(value: Any) -> Any:
    """Drop the card-only helper keys (leading underscore) before the result goes to the agent."""
    if isinstance(value, dict):
        return {k: strip_private(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [strip_private(v) for v in value]
    return value


def alerts_card(r: dict[str, Any]) -> str:
    alerts = r.get("alerts") or []
    where = r.get("where") or (r.get("place") or {}).get("name") or "this place"
    warnings = [n for n in r.get("notes") or [] if n.startswith("⚠️")]
    # a country that lists warnings by area name: its note says how many orange/red are elsewhere; name them
    elsewhere = [] if r.get("_exact", True) else _elsewhere(r.get("orange_and_red_in_country") or [])
    if not alerts:
        if r.get("_exact", True):
            return "\n".join([f"✅ No active alerts for {where}", *warnings])
        return "\n".join([f"**{where}** · alerts", *(warnings or ["⚠️ Alerts weren't checked here"]), *elsewhere])
    lines = [f"**{where}** · alerts"]
    statewide = r.get("place") is None  # a list for a whole state: say where each one is
    for a in alerts[:5]:
        lines.append(f"{_mark(a)} **{a['event']}**{_when(a)}")
        what = expected(a.get("description"), 280)
        if what:
            lines.append(f"   {what}")
            impact = _IMPACT.search(str(a.get("description") or ""))
            if impact and len(alerts) <= 3 and not a.get("life_threatening"):
                lines.append(f"   Impacts: {_sentences(impact.group(1), 180)}")
        elif headline := calm_headline(a):
            lines.append(f"   {headline}")
        if statewide and a.get("area"):
            lines.append(f"   📍 {_areas(a['area'])}")
        if a.get("life_threatening") and a.get("instruction"):
            lines.append(f"   👉 {_flat(a['instruction'], 280)}")
    if len(alerts) > 5:
        lines.append(f"…and {len(alerts) - 5} more")
    lines.extend(warnings)
    lines.extend(elsewhere)
    return "\n".join(lines)


def calm_headline(a: dict[str, Any]) -> str | None:
    """The alert's own headline when it says more than its name and times, without the NWS's capitals."""
    text = " ".join(str(a.get("headline") or "").split())
    if not text or text.lower().startswith(str(a.get("event") or "").strip().lower()):
        return None
    return text.capitalize() if text.isupper() else text


def _elsewhere(warnings: list[dict[str, Any]], groups: int = 5) -> list[str]:
    """Orange and red warnings elsewhere in the country, a line per kind: '🔴 Heavy rain · Kreis Calw, Enzkreis +6'."""
    kinds: dict[tuple[str, str], tuple[list[str], int]] = {}
    for w in warnings:
        names, more = kinds.get((str(w.get("level")), str(w.get("event"))), ([], 0))
        names.extend(n for n in w.get("regions") or [] if n and n not in names)
        kinds[(str(w.get("level")), str(w.get("event")))] = (names, more + (w.get("more_regions") or 0))
    lines = []
    for (level, event), (names, more) in list(kinds.items())[:groups]:
        rest = len(names) - 2 + more
        where = ", ".join(names[:2]) + (f" +{rest}" if rest > 0 else "")
        lines.append(f"{'🔴' if level == 'red' else '🟠'} {event}" + (f" · {where}" if where else ""))
    if len(kinds) > groups:
        lines.append(f"…and {len(kinds) - groups} more")
    return lines


def _areas(text: Any, limit: int = 70) -> str:
    """An NWS area list cut after whole names: 'Mono; Southern Sierra Nevada; Kern County; Tulare' ->
    'Mono; Southern Sierra Nevada +2'."""
    names = [n.strip() for n in str(text).split(";") if n.strip()]
    shown: list[str] = []
    for n in names:
        if shown and len("; ".join([*shown, n])) > limit:
            break
        shown.append(n)
    rest = len(names) - len(shown)
    return "; ".join(shown) + (f" +{rest}" if rest else "")


def _flat(text: Any, limit: int) -> str:
    """NWS text comes hard-wrapped at ~70 columns; join it and cut at a word."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit].rsplit(" ", 1)[0] + "…"


REPLY_HINT = ("Open with one or two sentences in your own voice that answer what was asked. Then a blank line and "
              "`card` exactly as written: it is already formatted for chat. After it, add only what the user would "
              "want and the card doesn't show; never repeat its numbers.")


def card_first(result: dict[str, Any], card: str) -> dict[str, Any]:
    """Put the card (and how to use it) first, where the model reads it before the raw data."""
    rest = {k: v for k, v in result.items() if k not in ("card", "how_to_reply")}
    return {"card": card, "how_to_reply": REPLY_HINT, **rest}
