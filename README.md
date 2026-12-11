# Spawn alert

Every 5 minutes, GitHub Actions runs your saved search (the same one pogocoordinates.com's
Search page runs, guest tier, no login) and pushes new matches to your phone with ntfy.

## Setup

1. Install **ntfy** on your phone (App Store / Play Store) and subscribe to a topic with a
   long random name, e.g. `spawns-7f3k9q2x`. Anyone who knows the name can read it, so don't
   use something guessable.
2. In this repo on GitHub, go to **Settings → Secrets and variables → Actions** and add:
   - Secret `SPAWN_LAT`, e.g. `40.7580`
   - Secret `SPAWN_LNG`, e.g. `-73.9855`
   - Secret `NTFY_TOPIC`, your topic name
   - (optional) Variable `SPAWN_RADIUS_KM` to override the default radius
3. **Actions** tab → **Spawn alert** → **Run workflow** to test it once.

To change your location later, edit the two secrets (works from the GitHub mobile site).

## Rules (`config.json`)

| field | meaning |
|---|---|
| `name` | shown in the notification |
| `pokemon` | list of names or Pokédex numbers; empty = any |
| `exclude` | names/numbers to skip |
| `iv_min` / `iv_max` | IV percent |
| `cp_min` / `cp_max`, `level_min` / `level_max` | optional |
| `radius_km`, `lat`, `lng` | override the default location for this rule |
| `priority` | ntfy priority 1–5 (5 = loudest) |
| `enabled` | `false` to switch a rule off |

Keep it to 3 rules or fewer: each rule is one request per run, and the site's terms ask
scripts to stay within what one person would do by hand.

## Limits

- Guest searches return at most 5 results per rule, so keep rules specific.
- Exact coordinates aren't included. Tap the notification to open the site and use
  **Get coords** (counts against the site's daily reveal limit).
- GitHub pauses scheduled workflows in public repos after 60 days with no commits.

## Run locally

```powershell
$env:SPAWN_LAT="40.7580"; $env:SPAWN_LNG="-73.9855"; python spawn_alert.py --dry-run
```
