"""Pokemon GO spawn alerts -> phone push via ntfy.

Runs the same search pogocoordinates.com's Search page runs (guest tier, no login),
once per rule, and pushes any new match to your ntfy topic.

Config:
  config.json            rules (which Pokemon / IV / radius)
  env SPAWN_LAT/LNG      your location (GitHub secrets in the cloud setup)
  env SPAWN_RADIUS_KM    optional default radius override
  env NTFY_TOPIC         your private ntfy topic
  env NTFY_SERVER        optional, default https://ntfy.sh

Usage:
  python spawn_alert.py            check once and notify
  python spawn_alert.py --dry-run  check once and print, no notifications
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_URL = "https://coordinates-api.pokemongopro.com/search"
SEARCH_PAGE = "https://pogocoordinates.com/search"
USER_AGENT = "personal-spawn-alert/1.0"
# The site's terms ask that scripts stay within what one person would do by hand.
# One request per rule per run, and at most this many rules.
MAX_RULES = 3


def norm(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def load_species():
    raw = json.loads((HERE / "pokemon_ids.json").read_text(encoding="utf-8-sig"))
    return {norm(k): v for k, v in raw.items()}


def resolve_pokemon(names, species):
    ids = []
    for n in names:
        if isinstance(n, int) or str(n).isdigit():
            ids.append(int(n))
            continue
        pid = species.get(norm(str(n)))
        if pid is None:
            sys.exit(f"config: unknown Pokemon name {n!r}")
        ids.append(pid)
    return ids


def build_query(rule, defaults, species, lat, lng):
    radius = rule.get("radius_km", defaults.get("radius_km", 2))
    return {
        "pvp_mode": False,
        "pvp_league": "great",
        "pvp_top_rank": None,
        "pvp_include_pre_evolutions": True,
        "pvp_min_cp": None,
        "pvp_min_level": None,
        "pokemon_ids": resolve_pokemon(rule.get("pokemon", []), species),
        "species_forms": [],
        "location": None,
        "local_area": False,
        "cp_min": rule.get("cp_min"),
        "cp_max": rule.get("cp_max"),
        "level_min": rule.get("level_min"),
        "level_max": rule.get("level_max"),
        "iv_mode": "percent",
        "iv_percent_min": rule.get("iv_min"),
        "iv_percent_max": rule.get("iv_max"),
        "raw_iv_atk": None,
        "raw_iv_def": None,
        "raw_iv_sta": None,
        "sizes": rule.get("sizes", []),
        "forms": [],
        "gender": None,
        "boosted": None,
        "weather_id": None,
        "min_ttl": None,
        "sort": "DSP",
        "center_lat": rule.get("lat", lat),
        "center_lng": rule.get("lng", lng),
        "radius_km": radius,
        "blacklist_pokemon_ids": resolve_pokemon(rule.get("exclude", []), species),
        "blacklist_species_forms": [],
        "blacklist_forms": [],
    }


def search(query):
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(query).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def minutes_left(spawn, now):
    try:
        t = datetime.fromisoformat(spawn["despawn_at"].replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return None
    return (t - now).total_seconds() / 60


def notify(server, topic, title, message, priority=4):
    payload = {
        "topic": topic,
        "title": title,
        "message": message,
        "tags": ["round_pushpin"],
        "priority": priority,
        "click": SEARCH_PAGE,
    }
    req = urllib.request.Request(
        server.rstrip("/"),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def load_seen(path):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def main():
    dry = "--dry-run" in sys.argv
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8-sig"))
    defaults = cfg.get("defaults", {})
    if os.environ.get("SPAWN_RADIUS_KM"):
        defaults["radius_km"] = float(os.environ["SPAWN_RADIUS_KM"])
    rules = [r for r in cfg.get("rules", []) if r.get("enabled", True)]
    if len(rules) > MAX_RULES:
        sys.exit(f"config: {len(rules)} rules enabled; keep it to {MAX_RULES} or fewer")

    try:
        lat = float(os.environ["SPAWN_LAT"])
        lng = float(os.environ["SPAWN_LNG"])
    except (KeyError, ValueError):
        sys.exit("Set SPAWN_LAT and SPAWN_LNG to your location")

    topic = os.environ.get("NTFY_TOPIC", "")
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
    if not dry and not topic:
        sys.exit("Set NTFY_TOPIC (or use --dry-run)")

    species = load_species()
    min_left = defaults.get("min_minutes_left", 5)
    seen_path = Path(os.environ.get("SEEN_FILE", HERE / "state" / "seen.json"))
    now = datetime.now(timezone.utc)
    seen = {k: v for k, v in load_seen(seen_path).items() if v > now.timestamp()}

    sent = 0
    for i, rule in enumerate(rules):
        if i:
            time.sleep(2)
        name = rule.get("name", f"rule {i + 1}")
        try:
            data = search(build_query(rule, defaults, species, lat, lng))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            print(f"[{name}] search failed: {e}", file=sys.stderr)
            continue
        results = data.get("results", [])
        print(f"[{name}] {len(results)} result(s), tier={data.get('tier')} cap={data.get('cap')}")
        for s in results:
            eid = str(s.get("encounter_id"))
            left = minutes_left(s, now)
            if eid in seen or (left is not None and left < min_left):
                continue
            iv = s.get("iv_percent")
            iv_txt = f"{iv:g}%" if isinstance(iv, (int, float)) else "?"
            title = f"{s.get('pokemon_name', '?')} {iv_txt} ({s.get('raw_iv', '?')})"
            lines = [
                f"CP {s.get('cp')} · L{s.get('level'):g}" if s.get("level") else f"CP {s.get('cp')}",
                f"{s.get('fast_move')} / {s.get('charge_move')}",
                s.get("location") or "",
                f"{int(left)} min left" if left is not None else "",
                f"Rule: {name}",
            ]
            msg = "\n".join(l for l in lines if l)
            if dry:
                print(f"  WOULD NOTIFY: {title} | {msg.replace(chr(10), ' | ')}")
            else:
                try:
                    notify(server, topic, title, msg, rule.get("priority", 4))
                    sent += 1
                except (urllib.error.URLError, TimeoutError) as e:
                    print(f"  notify failed: {e}", file=sys.stderr)
                    continue
            expires = now.timestamp() + (left or 60) * 60 + 300
            seen[eid] = expires

    if not dry:
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        seen_path.write_text(json.dumps(seen))
    print(f"done: {sent} notification(s) sent")


if __name__ == "__main__":
    main()
