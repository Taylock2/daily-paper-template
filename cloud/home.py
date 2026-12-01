#!/usr/bin/env python3
"""The front page's home data (weather, calendar, countdowns) without Home Assistant.

    python3 cloud/home.py am|pm|<special>   -> home.json

Weather comes from Open-Meteo (free, no key) for the place in config.toml [home].
Calendars are secret iCal links held in environment variables, named in [home.calendars];
a missing variable just leaves that calendar out. Recurring events need `recurring-ical-events`
(pip); without it the front page simply has no diary.
"""
import datetime
import json
import os
import sys
import urllib.parse
import urllib.request
import zoneinfo

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from settings import CONFIG  # noqa: E402

H = CONFIG["home"]
TZ = zoneinfo.ZoneInfo(H["timezone"])
WMO = [(0, "Sunny"), (1, "Mostly sunny"), (2, "Partly cloudy"), (3, "Cloudy"), (48, "Foggy"), (57, "Drizzle"),
       (67, "Rain"), (77, "Snow"), (82, "Showers"), (99, "Storms")]


def log(*a):
    print("[home]", *a, file=sys.stderr, flush=True)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "daily-paper/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def summary(code):
    return next((name for top, name in WMO if code <= top), "Unsettled")


def weather(first_day):
    q = urllib.parse.urlencode({
        "latitude": H["latitude"], "longitude": H["longitude"], "timezone": H["timezone"], "forecast_days": 5,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max"})
    d = json.loads(get("https://api.open-meteo.com/v1/forecast?" + q))["daily"]

    def day(i):
        return {"max": round(d["temperature_2m_max"][i]), "min": round(d["temperature_2m_min"][i]),
                "rain": d["precipitation_probability_max"][i] or 0,
                "uv": round(d["uv_index_max"][i] or 0), "summary": summary(d["weather_code"][i]),
                "label": datetime.date.fromisoformat(d["time"][i]).strftime("%a")}
    today = day(first_day)
    today["label"] = "Today" if first_day == 0 else "Tomorrow"
    today["next"] = [{k: v for k, v in day(i).items() if k in ("label", "max", "min", "summary")}
                     for i in (first_day + 1, first_day + 2)]
    return today


def events_between(names, start, end):
    """(start datetime or date, all_day, title) for every event in the named calendars."""
    try:
        import icalendar
        import recurring_ical_events
    except ImportError:
        log("recurring-ical-events not installed; no calendar")
        return []
    out = []
    for name in names:
        url = name if name.startswith("https://") else os.environ.get(name)
        if not url:
            log("calendar %s not set" % name)
            continue
        try:
            cal = icalendar.Calendar.from_ical(get(url))
        except Exception as e:  # one broken calendar never stops the paper
            log("calendar %s failed: %r" % (name, e))
            continue
        for ev in recurring_ical_events.of(cal).between(start, end):
            when = ev["DTSTART"].dt
            all_day = not isinstance(when, datetime.datetime)
            if not all_day:
                when = (when if when.tzinfo else when.replace(tzinfo=TZ)).astimezone(TZ)
            out.append((when, all_day, str(ev.get("SUMMARY", "")).strip()))
    return out


def clock(t):
    return t.strftime("%-I:%M%p").lower().replace(":00", ":00")


def main():
    edition = sys.argv[1] if len(sys.argv) > 1 else "am"
    now = datetime.datetime.now(TZ)
    today = now.date()
    day = today + datetime.timedelta(days=1 if edition == "pm" else 0)
    home = {"title": CONFIG["paper"]["title"], "date": today.isoformat(),
            "date_label": "%s %d %s" % (today.strftime("%A"), today.day, today.strftime("%B %Y")),
            "edition": edition, "time": now.strftime("%H%M%S")}
    if H.get("latitude") is None or H.get("longitude") is None:
        log("no location in config.toml [home]; no weather")
    else:
        try:
            home["weather"] = weather(1 if edition == "pm" else 0)
        except Exception as e:
            log("weather failed: %r" % e)
    cals = H.get("calendars", {})
    diary = events_between(cals.get("events", []), day, day + datetime.timedelta(days=1))
    if diary:
        home["events_title"] = "Tomorrow" if edition == "pm" else "Today"
        home["events"] = [{"sort": (w if isinstance(w, datetime.datetime) else datetime.datetime.combine(w, datetime.time(), TZ)).isoformat(),
                           "time": "" if all_day else clock(w), "title": t}
                          for w, all_day, t in sorted(diary, key=lambda e: (not e[1], str(e[0])))]
        home["events"].sort(key=lambda e: (e["time"] != "", e["sort"]))
    ahead = events_between(cals.get("holidays", []) + cals.get("countdowns", []),
                           day + datetime.timedelta(days=1), day + datetime.timedelta(days=int(H["coming_up_days"])))
    if ahead:
        seen, coming = set(), []
        for w, _, t in sorted(ahead, key=lambda e: str(e[0])):
            d = w.date() if isinstance(w, datetime.datetime) else w
            if (d, t) not in seen:
                seen.add((d, t))
                coming.append({"when": "%d %s" % (d.day, d.strftime("%b")), "title": t})
        home["coming_up"] = coming[:6]
    with open(os.path.join(HERE, "home.json"), "w", encoding="utf-8") as f:
        json.dump(home, f, ensure_ascii=False, indent=1)
    log("home.json: weather %s, %d events, %d coming up" % (
        "yes" if "weather" in home else "no", len(home.get("events", [])), len(home.get("coming_up", []))))


if __name__ == "__main__":
    main()
