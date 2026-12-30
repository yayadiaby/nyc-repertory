# NYC Repertory: notes for Claude

Live site: https://yayadiaby.github.io/nyc-repertory/ (GitHub Pages, repo yayadiaby/nyc-repertory, public).
Owner: Jacob (GitHub: yayadiaby). He isn't a developer: explain steps plainly and ask before pushing.

## What it is
One page listing screenings at 10 NYC theaters for today + the next 29 days (New York time):
Paris Theater, Film Forum, Metrograph, Film at Lincoln Center, IFC Center, MoMA, Roxy, Museum of the
Moving Image, Angelika NY, Village East. Anthology Film Archives was dropped on purpose: its robots.txt
disallows the calendar. Don't add it back.

## How it works
- `collector/` (Python: requests, BeautifulSoup/lxml, Playwright Chromium) scrapes each theater and writes
  `site/data.json`. `collect.py` is the entry point. `sources.py` has one function per theater.
  `common.py` has `Window` (30 days), `Screening`, `parse_time` and related helpers. `films.py` adds TMDB
  posters, descriptions and directors, cached between runs in data.json (`film_lookups`).
  `film_overrides.json` maps title → TMDB id (or null) to fix bad matches.
- `.github/workflows/update.yml` runs at 12:23 and 20:23 UTC and on every push: a collect job, then a
  deploy-pages job. It reads the previous data.json from the live site. If a theater fails, its last good
  rows are kept and marked stale. Problems open or update a GitHub issue labeled `collector-alert`, which
  closes itself once a run is clean. `sources.WARNINGS` carries partial-result warnings.
- `site/index.html` is the whole front end (vanilla JS, no build step):
  - Filters: theater, date, start-time slider (defaults to all hours), format.
  - Day → theater layout with sticky date and theater headers; repeat-run callouts.
  - Posters; film pages at `#film-<key>`.
  - Google sign-in (Firebase Auth) and bookmarks in Firestore at `users/{uid}/bookmarks`. Signed-out
    bookmarks live in localStorage and merge in on sign-in.
  - "Want to see" calendar.
  - Friends: usernames, `?add=<username>` invite links, requests and accept, friends' saves in their own
    colors.
  - On phones, the Want to see order is: calendar, saved list, Friends.
- `firestore.rules` is a copy of the rules published in the Firebase console (project `nyc-repertory`).
  Editing the file does nothing: Jacob pastes changes into the console and clicks Publish.

## Secrets and safety
- TMDB key: GitHub Actions secret `TMDB_API_KEY`. Never ask Jacob to paste it in chat.
- The Firebase web config in index.html is public by design. Data is protected by the Firestore rules: each
  user writes only their own data, and accepted friends can read each other's bookmarks.
- The TMDB attribution line in the footer is required by their terms. Keep it.
- Respect robots.txt and bot protection. Film Forum's ticketing site (my.filmforum.org) sits behind
  Incapsula and turns GitHub's servers away. Don't try to get around that.

## Tests
`python3 tests/test_offline.py`, `python3 tests/test_films.py`, `python3 tests/test_credits.py`, `python3 tests/test_filmforum.py` (uses
`tests/fixtures/`). They run offline, with no network access.

## Open items (as of Dec 29, 2026)
- **MoMA:** the alert says no formats come back from event pages, and listings stop early ("Show more
  events" loading stalls). Not investigated yet.
- **Film Forum:** the collector reads the "Playing This Week" tabs (7 days, all films), film pages (series
  dates beyond the week, 35mm), and /events (Q&As, intros). First-run times more than a week out exist only
  on the ticketing site, so they're missing. Offered idea, not built: a "playing Dec 11–17, times not
  posted yet" line on those days.
- Some theaters (Angelika, Village East) don't post a full 30 days ahead. That's expected.
