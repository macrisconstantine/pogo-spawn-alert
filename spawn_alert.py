"""Pokemon GO spawn alerts -> phone push via ntfy.

Runs the same search pogocoordinates.com's Search page runs (guest tier, no login),
once per rule, and pushes any new match to your ntfy topic.

Config:
  config.json            rules (which Pokemon / IV / radius)
  env SPAWN_LAT/LNG      home location (GitHub secrets in the cloud setup)
  env SPAWN_LOCATION     optional "lat,lng[,timestamp]" sent from your phone; overrides
                         home until it's older than defaults.phone_location_max_age_hours
  env SPAWN_RADIUS_KM    optional default radius override
  env NTFY_TOPIC         your private ntfy topic
  env NTFY_SERVER        optional, default https://ntfy.sh

Usage:
  python spawn_alert.py            check once and notify
  python spawn_alert.py --dry-run  check once and print, no notifications
"""
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_URL = "https://coordinates-api.pokemongopro.com/search"
REVEAL_URL = "https://coordinates-api.pokemongopro.com/reveal"
SEARCH_PAGE = "https://pogocoordinates.com/search"
USER_AGENT = "personal-spawn-alert/1.0"
# The site's terms ask that scripts stay within what one person would do by hand.
# One request per rule per run, and at most this many rules.
MAX_RULES = 3


def norm(name):
    name = name.replace("♀", "f").replace("♂", "m")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()  # Flabébé
    return re.sub(r"[^a-z0-9]", "", name.lower())


def load_species():
    raw = json.loads((HERE / "pokemon_ids.json").read_text(encoding="utf-8-sig"))
    return {norm(k): v for k, v in raw.items()}


def resolve_pokemon(names, species, strict=True):
    ids = []
    for n in names:
        if isinstance(n, int) or str(n).strip().isdigit():
            ids.append(int(n))
            continue
        pid = species.get(norm(str(n)))
        if pid is None:
            if strict:
                sys.exit(f"config: unknown Pokemon name {n!r}")
            # A typo in a hand-edited list shouldn't stop every alert.
            print(f"warning: unknown Pokemon name {n!r} in skip list, ignoring", file=sys.stderr)
            continue
        ids.append(pid)
    return ids


def read_name_list(filename):
    """One Pokemon per line (name or Pokedex number); commas also work; # starts a comment."""
    try:
        text = (HERE / filename).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        print(f"warning: {filename} not found, skipping nothing", file=sys.stderr)
        return []
    names = []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        names += [p.strip() for p in line.split(",") if p.strip()]
    return names


def rule_excludes(rule, species):
    ids = resolve_pokemon(rule.get("exclude", []), species)
    if rule.get("exclude_file"):
        ids += resolve_pokemon(read_name_list(rule["exclude_file"]), species, strict=False)
    return sorted(set(ids))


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
        "blacklist_pokemon_ids": rule_excludes(rule, species),
        "blacklist_species_forms": [],
        "blacklist_forms": [],
    }


class Auth:
    """Optional site login: the JWT the site keeps in localStorage['jwt'].
    If it's rejected (expired), drop it and carry on as a guest."""
    token = os.environ.get("POGO_JWT", "").strip() or None
    original = token
    expired = False


def api_post(url, body, timeout):
    for attempt in (0, 1):
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if Auth.token:
            headers["Authorization"] = f"Bearer {Auth.token}"
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 401 and Auth.token and attempt == 0:
                print("site login rejected (expired?); continuing as guest", file=sys.stderr)
                Auth.token, Auth.expired = None, True
                continue
            raise


def search(query):
    return api_post(API_URL, query, 30)


def despawn_time(spawn):
    try:
        return datetime.fromisoformat(spawn["despawn_at"].replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def minutes_left(spawn, now):
    t = despawn_time(spawn)
    return None if t is None else (t - now).total_seconds() / 60


def get_tz(name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # missing tzdata (some Windows installs) or bad name
        print(f"timezone {name!r} unavailable, using UTC", file=sys.stderr)
        return timezone.utc


def clock(t, tz):
    s = t.astimezone(tz).strftime("%I:%M %p")
    return s[1:] if s.startswith("0") else s


class RateLimited(Exception):
    pass


def reveal(code):
    """Same call as the site's 'Get coords' button. Counts against the free reveal limit."""
    try:
        d = api_post(REVEAL_URL, {"code": code}, 20)
    except urllib.error.HTTPError as e:
        if e.code in (402, 403, 429):
            raise RateLimited(f"HTTP {e.code}") from e
        raise
    return float(d["lat"]), float(d["lng"])


def maps_url(lat, lng):
    return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"


def edit_url(filename):
    """GitHub's edit page for a repo file, when running in GitHub Actions."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return None
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    return f"{server}/{repo}/edit/{branch}/{filename}"


def notify(server, topic, title, message, priority=4, coords=None, caught_url=None):
    payload = {
        "topic": topic,
        "title": title,
        "message": message,
        "tags": ["round_pushpin"],
        "priority": priority,
        "click": maps_url(*coords) if coords else SEARCH_PAGE,
    }
    actions = []  # ntfy shows up to 3 buttons
    if coords:
        lat, lng = coords
        actions.append({"action": "view", "label": "Directions",
                        "url": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode=walking"})
        actions.append({"action": "view", "label": "Open site", "url": SEARCH_PAGE})
    if caught_url:
        actions.append({"action": "view", "label": "Caught it", "url": caught_url})
    if actions:
        payload["actions"] = actions
    req = urllib.request.Request(
        server.rstrip("/"),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def phone_location(value, max_age_hours):
    """Parse SPAWN_LOCATION: "lat,lng" or "lat,lng,timestamp" (Unix seconds or ISO 8601).
    With a timestamp older than max_age_hours, return None so the home location is used."""
    parts = [p.strip() for p in value.split(",")] if value.strip() else []
    if len(parts) < 2:
        return None
    try:
        lat, lng = float(parts[0]), float(parts[1])
    except ValueError:
        print("warning: SPAWN_LOCATION isn't 'lat,lng'; ignoring it", file=sys.stderr)
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        print("warning: SPAWN_LOCATION out of range; ignoring it", file=sys.stderr)
        return None
    if len(parts) >= 3 and parts[2]:
        stamp = ",".join(parts[2:])
        try:
            when = datetime.fromtimestamp(float(stamp), timezone.utc)
        except ValueError:
            try:
                when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
            except ValueError:
                print("warning: can't read SPAWN_LOCATION time; treating it as current", file=sys.stderr)
                return lat, lng
        age_h = (datetime.now(timezone.utc) - when).total_seconds() / 3600
        if age_h > max_age_hours:
            print(f"phone location is {age_h:.1f} h old; falling back to home")
            return None
    return lat, lng


def load_state(path):
    try:
        st = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        st = {}
    if "seen" not in st:  # older flat format: {encounter_id: expiry}
        st = {"seen": st}
    st.setdefault("reveals", {"day": "", "count": 0})
    return st


def main():
    dry = "--dry-run" in sys.argv
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8-sig"))
    defaults = cfg.get("defaults", {})
    if os.environ.get("SPAWN_RADIUS_KM"):
        defaults["radius_km"] = float(os.environ["SPAWN_RADIUS_KM"])
    rules = [r for r in cfg.get("rules", []) if r.get("enabled", True)]
    if len(rules) > MAX_RULES:
        sys.exit(f"config: {len(rules)} rules enabled; keep it to {MAX_RULES} or fewer")
    # Test mode (manual run with "test" ticked): one alert for any spawn nearby,
    # so you can check notifications and coordinates without waiting for a match.
    test = os.environ.get("SPAWN_TEST", "").lower() in ("1", "true")
    if test:
        rules = [{"name": "TEST alert (manual run)", "pokemon": [], "radius_km": 5}]

    lat = lng = None
    try:
        lat = float(os.environ["SPAWN_LAT"])
        lng = float(os.environ["SPAWN_LNG"])
    except (KeyError, ValueError):
        pass
    phone = phone_location(os.environ.get("SPAWN_LOCATION", ""),
                           float(defaults.get("phone_location_max_age_hours", 3)))
    if phone:
        lat, lng = phone
        print("using location sent from phone")
    elif lat is not None:
        print("using home location")
    else:
        sys.exit("Set SPAWN_LAT and SPAWN_LNG (home), or SPAWN_LOCATION from your phone")

    topic = os.environ.get("NTFY_TOPIC", "")
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
    if not dry and not topic:
        sys.exit("Set NTFY_TOPIC (or use --dry-run)")

    species = load_species()
    min_left = defaults.get("min_minutes_left", 5)
    tz = get_tz(os.environ.get("SPAWN_TZ") or defaults.get("timezone", "UTC"))
    seen_path = Path(os.environ.get("SEEN_FILE", HERE / "state" / "seen.json"))
    now = datetime.now(timezone.utc)
    state = load_state(seen_path)
    seen = {k: v for k, v in state["seen"].items() if v > now.timestamp()}
    today = now.strftime("%Y-%m-%d")
    reveals = state["reveals"] if state["reveals"].get("day") == today else {"day": today, "count": 0}
    max_reveals = int(defaults.get("max_reveals_per_day", 20))
    # In --dry-run, only reveal when asked with --reveal, so testing doesn't use up reveals.
    reveal_ok = (not dry) or "--reveal" in sys.argv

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
        if Auth.token and data.get("tier") == "non_logged_in":
            # The site quietly treats a stale token as a guest instead of rejecting it.
            print("site login not accepted (expired?); continuing as guest", file=sys.stderr)
            Auth.token, Auth.expired = None, True
        results = data.get("results", [])
        print(f"[{name}] {len(results)} result(s), tier={data.get('tier')} cap={data.get('cap')}")
        for s in results:
            eid = str(s.get("encounter_id"))
            left = minutes_left(s, now)
            if (eid in seen and not test) or (left is not None and left < min_left):
                continue
            iv = s.get("iv_percent")
            iv_txt = f"{iv:g}%" if isinstance(iv, (int, float)) else "?"
            title = f"{s.get('pokemon_name', '?')} {iv_txt} ({s.get('raw_iv', '?')})"
            gone = despawn_time(s)
            if gone is not None:
                title += f" · until {clock(gone, tz)}"
                timer_line = f"Despawns {clock(gone, tz)} ({int(left)} min left at alert time)"
                if s.get("despawn_verified") is False:
                    timer_line += ", estimated"
            else:
                timer_line = "Despawn time unknown"

            coords, coord_note = None, ""
            want = rule.get("reveal_coords", defaults.get("reveal_coords", True))
            if want and reveal_ok and s.get("reveal_code"):
                if reveals["count"] >= max_reveals:
                    coord_note = "Daily reveal cap reached, tap to open site"
                else:
                    try:
                        coords = reveal(s["reveal_code"])
                        reveals["count"] += 1
                    except RateLimited as e:
                        print(f"  reveal rate-limited ({e}); skipping reveals this run", file=sys.stderr)
                        reveal_ok = False
                        coord_note = "Site reveal limit hit, tap to open site"
                    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
                        print(f"  reveal failed: {e}", file=sys.stderr)
                        coord_note = "Couldn't get coords, tap to open site"

            lines = [
                f"CP {s.get('cp')} · L{s.get('level'):g}" if s.get("level") else f"CP {s.get('cp')}",
                f"{s.get('fast_move')} / {s.get('charge_move')}",
                s.get("location") or "",
                timer_line,
                f"{coords[0]:.6f},{coords[1]:.6f} (tap for map)" if coords else coord_note,
                f"Rule: {name}",
            ]
            msg = "\n".join(l for l in lines if l)
            if dry:
                print(f"  WOULD NOTIFY: {title} | {msg.replace(chr(10), ' | ')}")
            else:
                try:
                    caught = edit_url(rule["exclude_file"]) if rule.get("exclude_file") else None
                    notify(server, topic, title, msg, rule.get("priority", 4), coords, caught)
                    sent += 1
                    # Public logs: say whether coords were included, never what they are.
                    print(f"  alert sent, exact coords: {'yes' if coords else 'no'}")
                except (urllib.error.URLError, TimeoutError) as e:
                    print(f"  notify failed: {e}", file=sys.stderr)
                    continue
            expires = now.timestamp() + (left or 60) * 60 + 300
            seen[eid] = expires
            if test:
                break

    login_warned = state.get("login_warned", "")
    if Auth.expired and not dry:
        tag = hashlib.sha256(Auth.original.encode()).hexdigest()[:16]
        if login_warned != tag:  # warn once per token, not every run
            try:
                notify(server, topic, "Spawn alert: site login expired",
                       "Alerts keep working as a guest. To restore logged-in limits, copy a fresh "
                       "token from pogocoordinates.com and update the POGO_JWT secret.", 3)
                login_warned = tag
            except (urllib.error.URLError, TimeoutError) as e:
                print(f"  notify failed: {e}", file=sys.stderr)

    if not dry:
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        seen_path.write_text(json.dumps({"seen": seen, "reveals": reveals,
                                         "login_warned": login_warned}))
    print(f"done: {sent} notification(s) sent, {reveals['count']} reveal(s) used today")


if __name__ == "__main__":
    main()
