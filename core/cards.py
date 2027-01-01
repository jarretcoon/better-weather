"""Chat cards for the tools beyond now, forecast and alerts (those are in display.py): storm risk, air, history,
forecast confidence, best times, the scorecard, travel, water and storm science.

Same look: "**Place** · what this is", then short lines with one emoji that means something each. A card only says
what its result says: a part that didn't answer is named, never papered over."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from .display import _alert_lines, _chance, _day_and_clock, card_first, icon

Card = Callable[[dict[str, Any]], str]


def attach(result: dict[str, Any], build: Card) -> dict[str, Any]:
    """*result* with its card first. An error has none: its own words are the answer."""
    return result if "error" in result else card_first(result, build(result))


def _head(r: dict[str, Any], what: str) -> str:
    return f"**{(r.get('place') or {}).get('name') or 'This place'}** · {what}"


def _warnings(r: dict[str, Any]) -> list[str]:
    return [n for n in r.get("notes") or [] if n.startswith("⚠️")]


# --- storm risk -----------------------------------------------------------------------------------

_RISK = {0: "✅", 1: "🌩️", 2: "🟢", 3: "🟡", 4: "🟠", 5: "🔴", 6: "🟣"}  # the SPC's own colors from 1 of 5 up
STRONG_GUST = {"mph": 40, "km/h": 65}


def _risk_day(day: dict[str, Any]) -> str:
    """Which day an outlook is about, from its own times: day 1 is "Today", "Until 6 AM" in the small hours, or
    "Tomorrow" on a late evening out west (the new day 1 comes out at 06Z, 10 PM Pacific)."""
    begins = _day_and_clock(str(day.get("valid_from") or ""))[0]
    if day.get("day") == 1 and begins != "tomorrow":
        to = str(day.get("valid_to") or "")
        return "Today" if not to or _day_and_clock(to)[0] else f"Until {to}"
    return begins[:1].upper() + begins[1:] if begins else "Today"


def severe_card(r: dict[str, Any], alerts_checked: bool, failed: Sequence[str]) -> str:
    lines = [_head(r, "storm risk")]
    lines += _alert_lines([*(r.get("storm_alerts") or []), *(r.get("other_alerts") or [])], what=False)
    outlook = r.get("spc_outlook") or []
    for day in outlook:
        risk = str(day.get("risk") or "")
        odds = [f"{name} {v['chance_within_25_miles_pct']}%" for name, v in (day.get("hazards") or {}).items()
                if isinstance(v, dict) and v.get("chance_within_25_miles_pct")]
        lines.append(f"{_RISK.get(day.get('level'), '⛈️')} **{_risk_day(day)}** · {risk}"
                     + (f" · {', '.join(odds)} within 25 mi" if odds else ""))
    model = r.get("model_next_48h") or {}
    if model.get("thunderstorm_hours"):
        lines.append(f"⛈️ Models bring thunderstorms in around {model.get('first_thunder')}")
    gust = str(model.get("max_gust") or "").split()
    if len(gust) == 2 and gust[0].isdigit() and int(gust[0]) >= STRONG_GUST.get(gust[1], 40):
        lines.append(f"💨 Gusts to {model['max_gust']} around {model.get('max_gust_at')}")
    if len(lines) == 1:  # nothing above: say what was read, and only that (the summary already words it)
        said = str(r.get("summary") or "").replace(" (official warnings weren't checked here)", "")   # its note says so
        lines += [line for line in said.splitlines() if not line.startswith("⚠️ Couldn't check")]
    notes = [n for n in _warnings(r) if not (failed and "could not be checked right now" in n)]
    if failed:
        notes.append(f"⚠️ Couldn't check: {', '.join(failed)}. Don't take this as an all-clear.")
    elif alerts_checked and not (r.get("storm_alerts") or r.get("other_alerts")) and outlook:
        lines.append("✅ No watches or warnings")
    return "\n".join([*lines, *notes])


# --- air ------------------------------------------------------------------------------------------

_AIR = {"Good": "🟢", "Fair": "🟢", "Moderate": "🟡", "Unhealthy for sensitive groups": "🟠", "Poor": "🟠",
        "Unhealthy": "🔴", "Very poor": "🔴", "Very unhealthy": "🟣", "Hazardous": "🟤", "Extremely poor": "🟤"}


def air_card(r: dict[str, Any]) -> str:
    lines = [_head(r, "air")]
    now, worst = r.get("air_quality") or {}, r.get("next_24h_worst_air") or {}
    if now.get("index") is not None:
        main = f" · mostly {now['main_pollutant']}" if now.get("main_pollutant") else ""
        lines.append(f"{_AIR.get(str(now.get('category')), '⚪')} **{now['index']} {now.get('category')}** "
                     f"({now.get('scale')}){main}")
    else:
        lines.append("⚠️ No air quality reading right now")
    if worst.get("value") is not None and worst["value"] > (now.get("index") or 0) + 5:
        lines.append(f"📈 Worst in the next 24 h: {_AIR.get(str(worst.get('category')), '⚪')} {worst['value']} "
                     f"{worst.get('category')} around {worst.get('at')}")
    uv, peak = r.get("uv_now") or {}, r.get("next_24h_peak_uv") or {}
    if peak.get("value") is not None and peak["value"] >= 0.5:
        # the sun is down (or it's a dark winter day): only the peak means anything
        now_uv = f"{uv['index']} now, " if (uv.get("index") or 0) >= 0.5 else ""
        level = str(peak.get("level")).lower()
        day, at = _day_and_clock(str(peak.get("at") or ""))   # "around 1 PM", "tomorrow around 12 PM"
        when = f"{day} around {at}".strip()
        lines.append(f"☀️ UV {now_uv}peaks at {peak['value']} ({level}) {when}")
    if r.get("pollen"):
        active = ", ".join(f"{k} {v}" for k, v in r["pollen"].items() if v and v != "none")
        lines.append(f"🌼 Pollen: {active or 'none'}")
    lines += [f"💨 {n}" for n in r.get("notes") or [] if "smoke" in n]
    return "\n".join(lines)


# --- history --------------------------------------------------------------------------------------

def _date(iso: Any, year: bool = False) -> str:
    try:
        d = date.fromisoformat(str(iso))
    except ValueError:
        return str(iso)
    return f"{d:%a} {d:%b} {d.day}" + (f", {d.year}" if year else "")


def _fell(d: dict[str, Any]) -> str:
    """' · ☔ 0.42 in · ❄️ 3.1 in'; a dry day says so."""
    amount = str(d.get("precip") or "")
    wet = bool(amount) and any(ch in "123456789" for ch in amount)
    out = f" · ☔ {amount}" if wet else " · dry" if amount and not d.get("snow") else ""
    return out + (f" · ❄️ {d['snow']}" if d.get("snow") else "")


def history_card(r: dict[str, Any]) -> str:
    days = r.get("days") or []
    unit = "°C" if r.get("units") == "metric" else "°F"
    if r.get("from") == r.get("to"):
        lines = [_head(r, _date(r.get("from"), year=True))]
        if days:
            d = days[0]
            about = "about " if d.get("estimated") else ""
            lines.append(f"🌡️ High {about}**{d.get('high', '–')}{unit}** · low {d.get('low', '–')}°{_fell(d)}")
        comp = r.get("normals_and_records") or {}
        if comp.get("normal_high") is not None:
            diff = comp.get("high_vs_normal")
            than = "" if diff is None else (" · right at normal" if diff == 0 else
                                            f" · {abs(diff)}° {'warmer' if diff > 0 else 'colder'} than normal")
            lines.append(f"📊 Normal {comp['normal_high']}° / {comp.get('normal_low', '–')}°{than}")
        if comp.get("record_high"):
            since = f" (since {comp['records_since']})" if comp.get("records_since") else ""
            lines.append(f"🏆 Records {comp['record_high']}, {comp.get('record_low')}{since}")
        for key, kind in (("this_day_set_the_record_high", "high"), ("this_day_set_the_record_low", "low")):
            if comp.get(key):
                lines.append(f"🎉 That day set the record {kind}")
    else:
        lines = [_head(r, f"{_date(r.get('from'))} to {_date(r.get('to'), year=True)}")]
        t = r.get("totals") or {}
        if t:
            lines.append(f"📊 Average {t.get('avg_high', '–')}{unit} / {t.get('avg_low', '–')}°"
                         + (f" · {t['precip_total']} of rain and melted snow" if t.get("precip_total") else ""))
        if len(days) <= 10:
            lines += [f"**{_date(d['date'])}** {d.get('high', '–')}° / {d.get('low', '–')}°{_fell(d)}"
                      + (" (estimate)" if d.get("estimated") else "") for d in days]
        elif t:  # a month is a wall of rows: its extremes say more
            warm = max((d for d in days if "high" in d), key=lambda d: d["high"], default=None)
            cold = min((d for d in days if "low" in d), key=lambda d: d["low"], default=None)
            if warm:
                lines.append(f"🔥 Warmest {warm['high']}° on {_date(warm['date'])}")
            if cold:
                lines.append(f"🥶 Coldest {cold['low']}° on {_date(cold['date'])}")
    if not days:
        lines.append("No data came back for those dates")
    lines += [f"ℹ️ {n}" for n in r.get("notes") or [] if n.startswith("Today's numbers")]
    return "\n".join([*lines, *_warnings(r)])


# --- how sure the forecast is ---------------------------------------------------------------------

_SURE = {"high": "🟢", "medium": "🟡", "low": "🔴"}


def confidence_card(r: dict[str, Any]) -> str:
    metric = r.get("units") == "metric"
    lines = [_head(r, "how sure is the forecast?" + (" · °C" if metric else ""))]
    days = r.get("days") or []
    for d in days:
        snow = d.get("chance_any_snow_pct") or 0
        wet = d.get("chance_any_precip_pct")
        bits = ""
        if snow >= 20 and snow >= (wet or 0) - 20:  # the snow is most of what falls
            big = d.get("chance_two_inches_plus_pct")
            bits = f" · ❄️ {snow}%" + (f" ({big}% for {'5+ cm' if metric else '2+ in'})" if big else "")
        elif wet is not None and wet >= 10:
            soaking = d.get("chance_half_inch_plus_pct")
            falls = "❄️" if d.get("falls_as") == "snow" else "☔"
            bits = f" · {falls} {wet}%" + (f" ({soaking}% for {'13+ mm' if metric else '½+ in'})" if soaking else "")
        elif wet is not None:
            bits = " · dry"
        lines.append(f"{_SURE.get(d.get('temperature_confidence'), '⚪')} **{str(d.get('day')).split()[0]}** "
                     f"{d.get('high_likely_range')} / {d.get('low_likely_range') or '–'}{bits}")
    if days:
        lines.append(f"🟢 sure · 🟡 fairly sure · 🔴 still open ({max(d.get('runs') or 0 for d in days)} model runs)")
    return "\n".join([*lines, *_warnings(r)])


# --- best time to … -------------------------------------------------------------------------------

_DOING = {"walk": "for a walk", "run": "to run", "bike": "to bike", "golf": "for golf", "mow": "to mow",
          "grill": "to grill", "outdoor": "to be outside", "car_wash": "to wash the car", "stargazing": "to stargaze"}


def best_time_card(r: dict[str, Any]) -> str:
    lines = [_head(r, f"best time {_DOING.get(str(r.get('activity')), 'to be outside')}")]
    for w in r.get("best_windows") or []:
        score = w.get("score") or 0
        mark = "🟢" if score >= 85 else "🟡" if score >= 70 else "🟠"
        start = str(w.get("from") or "")
        start = start if _day_and_clock(start)[0] else f"today {start}"
        bits = [f"feels {w['feels_like']}" if w.get("feels_like") else "",
                f"☔ {w['max_rain_chance_pct']}%" if (w.get("max_rain_chance_pct") or 0) >= 10 else "",
                f"💨 {w['max_wind']}" if w.get("max_wind") else ""]
        lines.append(" · ".join([f"{mark} **{start[:1].upper()}{start[1:]} to {w.get('to')}**", *filter(None, bits)]))
        watch = [x for x in w.get("watch_out_for") or [] if not x.endswith("rain chance")]
        if watch:
            lines.append(f"   Watch for: {', '.join(watch)}")
    if not r.get("best_windows"):
        lines.append(f"No good time in the next {r.get('days')} days")
    lines += [f"🤷 {n}" for n in r.get("notes") or [] if n.startswith("Nothing great")]
    return "\n".join(lines)


# --- which forecast is right ----------------------------------------------------------------------

def scorecard_card(r: dict[str, Any]) -> str:
    lines = [_head(r, "which forecast is right?")]
    rows = [x for x in r.get("ranking") or [] if x.get("days_ahead") == 1]
    for medal, row in zip(("🥇", "🥈", "🥉", "4.", "5.", "6."), rows, strict=False):
        rain = f" · rain right {row['rain_yes_no_right_pct']}%" if row.get("rain_yes_no_right_pct") is not None else ""
        lean = f" · runs {row['runs_warm_or_cold']}" if row.get("runs_warm_or_cold") else ""
        lines.append(f"{medal} **{row.get('source')}** · off by {row.get('avg_miss')}{rain}{lean}")
    if rows:
        lines.append(f"Tomorrow's high and low, {rows[0].get('samples')} days checked")
    lines += [f"⏳ {n}" for n in r.get("notes") or []]
    return "\n".join(lines)


# --- travel ---------------------------------------------------------------------------------------

_FLYING = {"VFR": "🟢", "MVFR": "🔵", "IFR": "🔴", "LIFR": "🟣"}  # the colors pilots know them by
_FLYING_WORDS = {"VFR": "good flying weather", "MVFR": "marginal", "IFR": "low clouds or poor visibility",
                 "LIFR": "very low clouds or visibility"}


def _miles(value: Any) -> str:
    return f"{str(value).removesuffix('+')}+ mi" if str(value).endswith("+") else f"{value} mi"


def _faa(status: Any) -> list[str]:
    if not isinstance(status, list):
        return [f"✅ {status}"] if status else []
    out = []
    for s in status:
        if s.get("only"):   # LAS, LAX and SAN are "closed" to unscheduled private planes all year: no traveler's news
            line = f"ℹ️ Closed only to {s['only']}, not to airline flights"
            out += [line] if line not in out else []
            continue
        if s.get("closed"):
            out.append(f"🛑 **Airport closed** · {s['closed']}")
            continue
        how_long = next((s[k] for k in ("Avg", "Max", "End_Time", "Reopen", "Min") if s.get(k)), None)
        label = "until" if s.get("End_Time") or s.get("Reopen") else "about"
        out.append(f"🛑 **{s.get('type')}**" + (f" · {s['Reason']}" if s.get("Reason") else "")
                   + (f" · {label} {how_long}" if how_long else ""))
    return out if any(not x.startswith("ℹ️") for x in out) else ["✅ No delays or closures reported", *out]


def _worse(cat: str, than: str) -> int:
    """How many steps worse for flying *cat* is (negative: better; 0 when either isn't known)."""
    order = list(_FLYING)
    return order.index(cat) - order.index(than) if cat in order and than in order else 0


def travel_card(r: dict[str, Any]) -> str:
    lines: list[str] = []
    a = r.get("airport") or {}
    if a:
        lines.append(f"**{a.get('airport')}** · flying weather")
        if a.get("error"):
            lines.append(f"⚠️ {a['error']}")
        lines += _faa(a.get("faa_status"))
        now = a.get("now") or {}
        if now:
            cat = str(now.get("flight_category") or "")
            code = cat.partition(": ")[0]
            meaning = _FLYING_WORDS.get(code, cat)
            bits = [meaning, now.get("temp"),
                    f"💨 {now['wind']}" if now.get("wind") else None,
                    f"visibility {_miles(now['visibility_mi'])}" if now.get("visibility_mi") is not None else None]
            lines.append(f"{_FLYING.get(code, '⚪')} **Now** · " + " · ".join(str(b) for b in bits if b))
        last = ""
        seen = str(now.get("flight_category") or "").partition(": ")[0]
        for f in a.get("forecast") or []:
            cat = str(f.get("flight_category") or "")
            passing = f.get("type") in ("temporarily", "possibly")   # what holds comes back after it
            if not cat:
                continue
            if f.get("from") == "now":
                if seen and _worse(cat, seen) <= 0:   # nothing the report above doesn't say already
                    last = last if passing else cat
                    continue
            elif cat == last and not f.get("type"):
                continue   # only what changes: the next hours at the same category add nothing
            kind = f" ({f['type']})" if f.get("type") else ""
            low = f" · clouds at {f['ceiling_ft']:,} ft" if f.get("ceiling_ft") and cat != "VFR" else ""
            start = f"until {f['to']}" if f.get("from") == "now" and f.get("to") else str(f.get("from") or "")
            lines.append(f"{_FLYING.get(cat, '⚪')} **{start[:1].upper()}{start[1:]}**{kind} · "
                         f"{_FLYING_WORDS.get(cat, cat)}{low}{' · 💨 ' + f['wind'] if f.get('wind') else ''}")
            last = last if passing else cat
        lines += [n for n in a.get("notes") or [] if n.startswith("⚠️")]
    d = r.get("destination") or {}
    if d:
        if lines:
            lines.append("")
        lines.append(_head(d, f"arriving {d.get('arriving')}" if d.get("arriving") else "arrival"))
        if d.get("error"):
            lines.append(f"⚠️ {d['error']}")
        e = d.get("expected") or {}
        if e:
            felt = e.get("feels_like")
            feels = f" · feels {felt[:-1]}" if felt and felt != e.get("temp") else ""
            lines.append(f"{icon(e.get('sky'))} **{e.get('temp', '–')}** {str(e.get('sky') or '').lower()}{feels}"
                         f"{_chance(e.get('precip_chance_pct'), e.get('sky'))}")
            if e.get("wind"):
                lines.append(f"💨 {e['wind']}")
        there = d.get("alerts_there")
        if there:
            lines += _alert_lines(there, what=False)
        elif there is not None:
            lines.append("✅ No alerts there right now")
        lines += [n for n in d.get("notes") or [] if n.startswith("⚠️")]
    return "\n".join(lines)


# --- water ----------------------------------------------------------------------------------------

_FLOOD = {"normal": "🟢", "near flood stage": "🟡", "minor flooding": "🟠", "moderate flooding": "🔴",
          "MAJOR FLOODING": "🟣"}


def water_card(r: dict[str, Any]) -> str:
    lines = [_head(r, "water")]
    gauges = (r.get("rivers") or {}).get("gauges") or []
    for g in gauges[:4]:
        unit = "m" if "flood_stages_m" in g else "ft"
        floods = (g.get(f"flood_stages_{unit}") or {}).get("minor")
        calm = isinstance(floods, (int, float)) and g.get("status") == "normal"
        at = f" · floods at {floods:g} {unit}" if calm else ""
        soon = str(g.get("forecast") or "")
        ahead = f" · forecast {soon}" if soon and not soon.endswith(", normal") else ""
        name = re.sub(r" \(in [A-Z0-9]+\)$", "", str(g.get("name")))  # the datum its feet count from
        lines.append(f"{_FLOOD.get(g.get('status'), '⚪')} **{name}** {g.get('level_now')} · "
                     f"{g.get('status')}{at}{ahead}")
    tides = r.get("tides") or {}
    if tides.get("next"):
        lines.append(f"🌊 **Tides** · {tides.get('station')}")
        lines += [f"   {'⬆️ High' if t.get('type') == 'high' else '⬇️ Low'} {t.get('time')}"
                  + (f" · {t['height_ft']:.1f} ft" if isinstance(t.get("height_ft"), (int, float)) else
                     f" · {t['height_m']:.1f} m" if isinstance(t.get("height_m"), (int, float)) else "")
                  for t in tides["next"][:4]]
    w = r.get("waves") or {}
    if w:
        frm = f" from the {w['from']}" if w.get("from") else ""
        lines.append(f"🏄 **Waves** {w.get('height_now')}{frm} · up to {w.get('highest_next_48h')} in the next 48 h")
    down = [n for n in r.get("notes") or [] if "unavailable" in n]
    lines += [f"⚠️ {n.split(' unavailable')[0]} couldn't be checked right now" for n in down]
    if len(lines) == 1:
        lines.append("No river gauges, tides or waves near here")
    return "\n".join(lines)


# --- storm science --------------------------------------------------------------------------------

def science_card(r: dict[str, Any]) -> str:
    lines = [_head(r, f"storm ingredients, {r.get('valid')}")]
    lines += [f"• {x}" for x in r.get("reading") or []]
    mixed = (r.get("parcels") or {}).get("mixed_layer_100hPa") or {}
    bits = [f"CAPE {mixed['cape_jkg']:,}" if isinstance(mixed.get("cape_jkg"), (int, float)) else "",
            f"shear {r['bulk_shear_0_6km']}" if r.get("bulk_shear_0_6km") else "",
            f"0–1 km helicity {r['helicity_0_1km']}" if r.get("helicity_0_1km") is not None else ""]
    lines.append("🔬 " + " · ".join(b for b in bits if b) + f" ({r.get('model')} model)")
    return "\n".join([*lines, *_warnings(r)])


# --- pictures -------------------------------------------------------------------------------------

def caption(r: dict[str, Any]) -> str:
    """One line for under a radar or satellite picture."""
    name = (r.get("place") or {}).get("name")
    kind = "📡" if "radar" in str(r.get("source", "")).lower() else "🛰️"
    loop = " (loop)" if r.get("animated") else ""
    return f"{kind} **{name}** · {r.get('source')}{loop}" + (f" · {r['image_time']}" if r.get("image_time") else "")

