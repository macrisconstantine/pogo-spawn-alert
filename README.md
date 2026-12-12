# Spawn alert

About every 8 minutes, GitHub Actions runs your saved search (the same one pogocoordinates.com's
Search page runs) and pushes new matches to your phone with ntfy.
Each alert includes the exact coordinates (revealed the same way as the site's **Get coords**
button); tap it to open Google Maps, or use the **Directions** button.

## Setup

1. Install **ntfy** on your phone (App Store / Play Store) and subscribe to a topic with a
   long random name, e.g. `spawns-7f3k9q2x`. Anyone who knows the name can read it, so don't
   use something guessable.
2. In this repo on GitHub, go to **Settings → Secrets and variables → Actions** and add:
   - Secret `SPAWN_LAT`, e.g. `40.7580`
   - Secret `SPAWN_LNG`, e.g. `-73.9855`
   - Secret `NTFY_TOPIC`, your topic name
   - (optional) Variable `SPAWN_RADIUS_KM` to override the default radius
3. **Actions** tab → **Spawn alert** → **Run workflow** to run it once. Tick **test** to get
   one sample alert for any spawn within 5 km, even if nothing matches your rules.

To change your location later, edit the two secrets (works from the GitHub mobile site).

### Run every 8 minutes with cron-job.org

GitHub's own scheduler is unreliable for new repos (here it didn't fire once in 3+ hours),
so a free outside timer starts the workflow instead, the same as pressing **Run workflow**.
GitHub's schedule stays on as an hourly backup.

1. **Make a token that can only start runs.** GitHub → **Settings → Developer settings →
   Personal access tokens → Fine-grained tokens → Generate new token**.
   - Repository access: **Only select repositories** → `pogo-spawn-alert`
   - Repository permissions: **Actions: Read and write** (nothing else)
   - Copy the token.
2. **Create the cron job.** Sign up at [cron-job.org](https://cron-job.org) (free), then
   **Create cronjob**:
   - **URL:** `https://api.github.com/repos/macrisconstantine/pogo-spawn-alert/actions/workflows/spawn-alert.yml/dispatches`
   - **Schedule:** custom, every 8 minutes (anything from 7 to 10 is fine)
   - **Advanced** tab:
     - Request method: **POST**
     - Headers:
       - `Authorization`: `Bearer ` + your token
       - `Accept`: `application/vnd.github+json`
       - `X-GitHub-Api-Version`: `2022-11-28`
       - `Content-Type`: `application/json`
     - Request body: `{"ref":"main"}`
   - Turn on the email notification for failed runs. That's how you'll hear if the token
     expires.
3. Use **Test run** in cron-job.org. A good response is **204 No Content**, and a new run
   appears in the repo's **Actions** tab.

When the token expires, cron-job.org starts getting 401 errors. Make a new token and
paste it into the `Authorization` header.

### Optional: use your site login

Logged in, searches return 10 results instead of 5 and coordinate reveals count against
your account rather than GitHub's shared servers (which often hit the guest reveal limit).

1. On a computer, open pogocoordinates.com while logged in.
2. Open DevTools (F12) → **Console**, run `localStorage.getItem("jwt")`, and copy the value
   without the quotes.
3. Add it as a repo secret named `POGO_JWT`.

The token acts as your login, so keep it in the secret only. When it expires you get one
"site login expired" alert and the script keeps running as a guest until you update it.

### Optional: follow your phone's location (iPhone)

An iPhone Shortcuts automation sends your location to the repo variable `SPAWN_LOCATION`
each time you open Pokémon GO. The script searches around it until it's more than
`phone_location_max_age_hours` (3) old, then goes back to the home secrets.

**1. Make a GitHub token that can only change that variable.**
GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** →
Generate new token. Repository access: **Only select repositories** → `pogo-spawn-alert`.
Permissions → Repository permissions → **Variables: Read and write**. Generate and copy it.

**2. Build the shortcut** (Shortcuts app → + → name it "Send spawn location"):

1. **Get Current Location**
2. **Get Details of Locations** → *Latitude* of *Current Location*
3. **Get Details of Locations** → *Longitude* of *Current Location*
   (tap the input and pick *Current Location* again)
4. **Format Date** → *Current Date*, Date Format **ISO 8601**, turn on *Include ISO 8601 Time*
5. **Text** → `Latitude,Longitude,Formatted Date` (insert the three variables with commas
   between them, no spaces)
6. **Get Contents of URL**
   - URL: `https://api.github.com/repos/macrisconstantine/pogo-spawn-alert/actions/variables/SPAWN_LOCATION`
   - Method: **PATCH**
   - Headers: `Authorization` = `Bearer YOUR_TOKEN`, `Accept` = `application/vnd.github+json`
   - Request Body: **JSON**, with Text fields `name` = `SPAWN_LOCATION` and `value` = the
     *Text* variable from step 5

Run it once by hand. It should finish without showing an error. Allow location access when
it asks.

**3. Run it automatically.** Shortcuts → Automation → + → **App** → choose Pokémon GO →
**Is Opened** → **Run Immediately** → pick "Send spawn location".

The token is stored in the shortcut, so don't share the shortcut. If it's ever exposed,
delete it on GitHub; it can't do anything except change that one variable.

## Rules (`config.json`)

| field | meaning |
|---|---|
| `name` | shown in the notification |
| `pokemon` | list of names or Pokédex numbers; empty = any |
| `exclude` | names/numbers to skip |
| `exclude_file` | a text file of names to skip, one per line (see below) |
| `iv_min` / `iv_max` | IV percent |
| `cp_min` / `cp_max`, `level_min` / `level_max` | optional |
| `radius_km`, `lat`, `lng` | override the default location for this rule |
| `priority` | ntfy priority 1–5 (5 = loudest) |
| `reveal_coords` | `false` to skip the coordinate reveal for this rule |
| `enabled` | `false` to switch a rule off |

`defaults.max_reveals_per_day` (20) caps how many coordinate reveals the script uses per day.
Past the cap, or if the site starts rate-limiting, alerts still arrive without coordinates.

### Caught list (`caught.txt`)

The "Perfect IV nearby" rule skips every Pokémon listed in `caught.txt`, so you only hear
about perfect-IV spawns you don't have yet. Add one name per line when you catch one.
Alerts from that rule have a **Caught it** button that opens the file in GitHub's editor;
add the name and commit. The next run picks it up.

Keep it to 3 rules or fewer: each rule is one request per run, and the site's terms ask
scripts to stay within what one person would do by hand.

## Limits

- Guest searches return at most 5 results per rule (10 logged in), so keep rules specific.
- Alert titles show the despawn clock time in `defaults.timezone` (America/Chicago).
- Coordinate reveals use the site's free-tier reveal limit, so keep rules picky. Broad rules
  that match constantly will burn through reveals.
- GitHub pauses its own (backup) schedule in public repos after 60 days with no commits.
  Runs started by cron-job.org keep going.

## Run locally

```powershell
$env:SPAWN_LAT="40.7580"; $env:SPAWN_LNG="-73.9855"; python spawn_alert.py --dry-run           # no reveals, no notifications
python spawn_alert.py --dry-run --reveal  # also reveals coords (uses reveals)
```
