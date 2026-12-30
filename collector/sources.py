"""One function per theater. Each returns (screenings, closed_days) for the collection window.

The methods mirror how each site actually publishes its schedule:
  paris       - the site's own showtime JSON (the one its schedule widget loads), read in a real browser
  filmforum   - ticketing calendar for times + each film page for 35mm/series info and later dates
  metrograph  - server-rendered calendar on /nyc/ (every day is in the page)
  filmlinc    - the showtimes JSON its Now Playing page loads
  ifc         - each film page's own schedule (now playing + coming soon), plus the homepage week
  moma        - films-only calendar, "Show more events" until the window is covered, then each event page for format
  roxy        - Now Showing page cards
  momi        - the public iCalendar feed for the screenings filter
  angelika    - Now Playing page, clicking through each date in the picker (NY and Village East)
"""
from __future__ import annotations

import datetime as dt
import difflib
import html as htmllib
import re
from collections import defaultdict

from bs4 import BeautifulSoup

from common import (NY, Screening, Window, find_format, get, infer_date, month_num, norm,
                    parse_time, smart_title)

WD = r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day"
WARNINGS: list[str] = []   # partial problems (a theater came back, but incomplete); collect.py alerts on these


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def browser_html(ctx, url: str, wait_ms: int = 2500) -> str:
    page = ctx.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(wait_ms)
        return page.content()
    finally:
        page.close()


# ======================================================================= Paris
def paris(w: Window, ctx):
    base = "https://www.paristheaternyc.com"
    page = ctx.new_page()
    page.goto(base, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    links = page.eval_on_selector_all('a[href*="/film/"]', "els => els.map(a => a.href)")
    by_slug = {}
    for href in links:
        slug = href.rstrip("/").split("/film/")[-1]
        by_slug[norm(re.sub(r"-paris$", "", slug).replace("-", " "))] = href
    out = []
    for d in w.dates():
        data = page.evaluate("async u => { const r = await fetch(u); return r.ok ? r.json() : null }",
                             f"/api/showtimes/by-date?date={d.isoformat()}")
        if not data:
            continue
        rel = data.get("relatedData") or {}
        films = {f["id"]: f["title"]["text"] for f in rel.get("films", [])}
        people = {p.get("id"): " ".join(x for x in ((p.get("name") or {}).get("givenName"),
                                                    (p.get("name") or {}).get("familyName")) if x)
                  for p in rel.get("castAndCrew", [])}
        hints = {}                      # film id -> (year, director), used to find the right poster
        for f in rel.get("films", []):
            names = [people.get(c.get("castAndCrewMemberId"), "") for c in f.get("directors") or []]
            hints[f["id"]] = ((f.get("releaseDate") or "")[:4], ", ".join(n for n in names if n))
        attrs = {}
        for a in rel.get("attributes", []):
            name = ((a.get("shortName") or {}).get("text") or (a.get("name") or {}).get("text") or "").strip()
            attrs[a["id"]] = name
        groups = defaultdict(list)
        for s in data.get("showtimes", []):
            if s["schedule"]["businessDate"] != d.isoformat():
                continue
            start = dt.datetime.fromisoformat(s["schedule"]["startsAt"]).astimezone(NY)
            names = tuple(attrs.get(i, "") for i in s.get("attributeIds", []))
            groups[(s["filmId"], names)].append((start.hour * 60 + start.minute, ""))
        for (fid, names), times in groups.items():
            title = films.get(fid, "Untitled")
            fmt = next((find_format(n) for n in names if find_format(n)), "")
            note = "With a short film" if any("short" in n.lower() for n in names) else ""
            key = norm(title)
            url = next((u for k, u in by_slug.items() if k == key or k.startswith(key) or key.startswith(k)), base)
            out.append(Screening("paris", d, title, sorted(times), fmt, note, url, *hints.get(fid, ("", ""))))
    page.close()
    return out, []


# ================================================================== Film Forum
def _ff_clean_title(t: str) -> str:
    """'Zhang Yimou’s RAISE THE RED LANTERN' -> 'Raise the Red Lantern'; keeps mixed-case titles as-is."""
    t = re.sub(r"\s+", " ", t).strip()
    toks = t.split(" ")
    caps = [bool(re.search(r"[A-Z]", x)) and not re.search(r"[a-z]", x) or not re.search(r"[A-Za-z]", x) for x in toks]
    best, cur, start = (0, 0, 0), 0, 0
    for i, c in enumerate(caps + [False]):
        if c:
            if cur == 0:
                start = i
            cur += 1
        else:
            if cur > best[0]:
                best = (cur, start, i)
            cur = 0
    if best[0] >= 1 and best[0] < len(toks):
        t = " ".join(toks[best[1]:best[2]])
    return smart_title(t)


FF_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _ff_week(html: str, w: Window):
    """The 'Playing This Week' tabs printed in every filmforum.org page: one tab per day, every film (first runs,
    series, Film Forum Jr.), times without AM/PM, '(OC)' on open-caption shows.
    Returns [(date, film_url, link_text, series_name, mins, oc)]."""
    box = soup(html).select_one(".showtimes-table")
    if not box:
        return []
    tabs = [(a.get_text(strip=True).lower()[:3], a["href"].lstrip("#")) for a in box.select('ul a[href^="#tabs-"]')]
    tabs = [(lab, tid) for lab, tid in tabs if lab in FF_DAYS]
    if not tabs:
        return []
    # the first tab is today on Film Forum's side; take the date nearest today with that weekday (handles a stale cache)
    first = FF_DAYS.index(tabs[0][0])
    d0 = min((w.start + dt.timedelta(days=k) for k in range(-3, 4) if (w.start + dt.timedelta(days=k)).weekday() == first),
             key=lambda c: abs((c - w.start).days))
    out = []
    for i, (lab, tid) in enumerate(tabs):
        d = d0 + dt.timedelta(days=i)
        tab = box.find(id=tid)
        if tab is None or FF_DAYS[d.weekday()] != lab:
            continue
        for p in tab.find_all("p"):
            film = p.select_one('strong a[href*="/film/"]') or p.select_one('a[href*="/film/"]')
            if not film:
                continue
            ser = p.select_one('a[href*="/series/"]')
            url = film["href"].split("#")[0].split("?")[0]
            for sp in p.find_all("span"):
                if "alert" in (sp.get("class") or []):
                    continue
                txt = sp.get_text(" ", strip=True)
                m = re.search(r"\d{1,2}:\d\d", txt)
                if m:
                    out.append((d, url, film.get_text(" ", strip=True), ser.get_text(" ", strip=True) if ser else "",
                                parse_time(m.group(0), assume_pm=True), "OC" in txt.upper()))
    return out


def _ff_events(html: str, w: Window):
    """filmforum.org/events: special screenings (Q&As, introductions) with their own date and time.
    Returns [(date, title, note, mins)]."""
    out = []
    for box in soup(html).select(".full-listing .film-details, .upcoming-events section"):
        a = box.select_one(".title a, h5 a, .title")
        det = box.select_one(".details, .showtimes")
        if not a or not det:
            continue
        parts = [x.strip() for x in re.split(r"<br\s*/?>", a.decode_contents()) if x.strip()]
        parts = [htmllib.unescape(re.sub(r"<[^>]+>", "", x)).replace("\xa0", " ").strip() for x in parts]
        if not parts:
            continue
        title, note = parts[0], " ".join(parts[1:])
        if title.endswith(":") and len(parts) > 1:      # "The Young Film Forum (YFF) Archive Dive: <br>TONI ERDMANN"
            title, note = parts[1], parts[0].rstrip(":")
        text = det.get_text("\n", strip=True)
        m = re.search(rf"{WD},\s+(\w+)\s+(\d{{1,2}})\s*\n\s*(\d{{1,2}}:\d\d)", text)
        if not m:
            continue
        d = infer_date(month_num(m.group(1)), int(m.group(2)), w)
        if d in w:
            out.append((d, title, note, parse_time(m.group(3), assume_pm=True)))
    return out


def _ff_page_sched(html: str, w: Window):
    """A film page's dated list ('Thursday, December 3 / 8:50 – 35mm'). Series and Film Forum Jr. films print every
    date; first runs only print their run ('Friday, December 11 – Thursday, December 17'), so they return {}."""
    s = soup(html)
    h = s.select_one(".main-title, h2.title, h2")
    title = _ff_clean_title(h.get_text(" ", strip=True)) if h else ""
    sched, day = {}, None
    det = s.select_one(".details")
    if det:
        for ln in (re.sub(r"<[^>]+>", "", x) for x in re.split(r"<br\s*/?>|</p>", str(det))):
            ln = htmllib.unescape(ln).replace("\xa0", " ").strip()
            m = re.match(rf"{WD},\s+(\w+)\s+(\d{{1,2}})$", ln)
            if m:
                day = infer_date(month_num(m.group(1)), int(m.group(2)), w)
                continue
            if day and re.match(r"^\d{1,2}:\d\d", ln):
                fmt = next((f"{f}mm" for f in ("35", "70", "16") if f"{f}mm" in ln.lower()), "")
                for t in re.findall(r"\d{1,2}:\d\d", ln):
                    sched[(day, parse_time(t, assume_pm=True))] = fmt
            elif day and ln:
                day = None
    return title, sched


def _ff_credits(html: str):
    """(year, director) from a film page: 'U.K., 1967 / Directed by Joseph Losey', or 'DIRECTED BY ...' on first runs."""
    year = director = ""
    for box in soup(html).select(".urgent, .copy"):
        for br in box.find_all("br"):
            br.replace_with("\n")
        for p in box.find_all("p"):
            for ln in (re.sub(r"\s+", " ", x).strip() for x in p.get_text().split("\n")):
                m = re.match(r"^[A-Z][^\d]{1,60}, ((?:18|19|20)\d\d)$", ln)
                if m and not year:
                    year = m.group(1)
                m = re.match(r"^(?:written\b.{0,40}?)?directed\b[^.]{0,40}?\bby (.{3,80})$", ln, re.I)
                if m and not director:
                    director = m.group(1).strip()
    return year, director


def filmforum(w: Window, ctx):
    site = "https://filmforum.org"
    absu = lambda u: u if u.startswith("http") else site + u
    pages_html = {p: get(site + p) for p in ("/now_playing", "/coming_soon")}
    film_urls, series_of, series_urls = set(), {}, {}
    for html in pages_html.values():
        s = soup(html)
        for a in s.select('a[href*="/film/"]'):
            film_urls.add(absu(a["href"].split("#")[0].split("?")[0]))
        for a in s.select('a[href*="/series/"]'):
            name = a.get_text(" ", strip=True)
            if name:
                series_urls[absu(a["href"].split("#")[0])] = smart_title(name)
    for surl, sname in series_urls.items():
        try:
            s = soup(get(surl))
        except RuntimeError:
            continue
        for junk in s.select(".showtimes-table, .sidebar, #sidebar, aside, [class*=sidebar], [id*=sidebar], header, footer, nav"):
            junk.decompose()
        for a in s.select('a[href*="/film/"]'):
            u = absu(a["href"].split("#")[0].split("?")[0])
            film_urls.add(u)
            series_of.setdefault(u, sname)

    # 1. this week, every film, from the 'Playing This Week' tabs
    week = _ff_week(pages_html["/now_playing"], w)
    for _, u, *_rest in week:
        film_urls.add(absu(u))
    if not week:
        WARNINGS.append("Film Forum: the 'Playing This Week' showtimes weren't found on filmforum.org, so this "
                        "week's first-run films may be missing.")

    # 2. each film page: proper title, formats, and the dated list series films print for every show
    pages = {}
    for u in sorted(film_urls):
        try:
            html = get(u, pause=0.5)
            pages[u] = dict(zip(("title", "sched"), _ff_page_sched(html, w)), credits=_ff_credits(html))
        except RuntimeError:
            continue
    by_title = {}
    for u, v in pages.items():
        if v["title"]:
            by_title.setdefault(norm(v["title"]), u)

    def find_url(raw):
        key = norm(_ff_clean_title(raw))
        if key in by_title:
            return by_title[key]
        hit = difflib.get_close_matches(key, list(by_title), n=1, cutoff=0.6)
        if hit:
            return by_title[hit[0]]
        return next((u for k, u in by_title.items() if key and len(key) > 3 and (key in k or k in key)), None)

    rows = {}   # (date, mins, normalized title) -> row

    def add(d, mins, url, raw_title, fmt="", oc=False, series=""):
        if d not in w or mins is None:
            return None
        info = pages.get(url or "", {})
        title = info.get("title") or _ff_clean_title(raw_title)
        k = (d, mins, norm(title))
        if k in rows:
            r = rows[k]
            r["oc"] = r["oc"] or oc
            r["fmt"] = r["fmt"] or fmt
            r["series"] = r["series"] or series
            return r
        fmt = fmt or info.get("sched", {}).get((d, mins), "")
        rows[k] = r = {"d": d, "mins": mins, "title": title, "url": url or site, "fmt": fmt, "oc": oc,
                       "series": series or series_of.get(url or "", ""), "event": ""}
        return r

    for d, u, raw, ser, mins, oc in week:
        u = absu(u)
        add(d, mins, u, raw, oc=oc, series=smart_title(ser) if ser else "")
    for u, v in pages.items():
        for (d, mins), fmt in v["sched"].items():
            add(d, mins, u, v["title"], fmt=fmt)

    # 3. the ticketing calendar has first-run times beyond this week, but it sits behind bot protection that
    #    usually turns GitHub's servers away; one plain attempt, and no alert when it is refused (that's expected)
    try:
        page = ctx.new_page()
        page.goto("https://my.filmforum.org/events", wait_until="domcontentloaded", timeout=45000)
        _ff_wait(page, 20000)
        cal = []
        for _ in range(3):
            cal += _ff_parse_calendar(page.inner_text("body"), w)
            if not cal or max(c[0] for c in cal) >= w.end:
                break
            nxt = page.locator('button:has-text("Next month"), a:has-text("Next month"), [aria-label*="Next month"]').first
            if not nxt.count():
                break
            nxt.click()
            _ff_wait(page, 20000)
        page.close()
    except Exception:  # noqa: BLE001
        cal = []
    for d, raw, mins, oc in cal:
        url = next((u for u, v in pages.items() if (d, mins) in v["sched"]), None) or find_url(raw)
        fm = re.search(r"-\s*(4K DCP|35mm|70mm|16mm)\s*$", raw, re.I)
        raw = re.sub(r"\s*-\s*(4K DCP|35mm|70mm|16mm)\s*$", "", raw, flags=re.I)
        add(d, mins, url, raw, fmt=(fm.group(1).replace("MM", "mm") if fm else ""), oc=oc)

    # 4. special screenings: label the Q&As and introductions, and add any show not listed above
    try:
        events = _ff_events(get(site + "/events"), w)
    except RuntimeError:
        events = []
    for d, raw, note, mins in events:
        url = find_url(raw)
        hit = next((r for r in rows.values() if r["d"] == d and r["mins"] == mins and
                    (r["url"] == url or difflib.SequenceMatcher(None, norm(r["title"]), norm(_ff_clean_title(raw))).ratio() > 0.6)), None)
        r = hit or add(d, mins, url, raw)
        if r is not None and note:
            r["event"] = note

    grouped = defaultdict(list)
    for r in rows.values():
        note = " · ".join(x for x in (r["series"], r["event"]) if x)
        tag = "OC" if r["oc"] else ("Q&A" if re.search(r"\bQ\s*&\s*A\b", r["event"]) else "")
        grouped[(r["d"], r["title"], r["fmt"] or "DCP", note, r["url"])].append((r["mins"], tag))
    return [Screening("filmforum", d, t, sorted(set(ts)), f, n, u, *pages.get(u, {}).get("credits", ("", ""))) for (d, t, f, n, u), ts in grouped.items()], []


def _ff_wait(page, ms: int = 30000):
    """Wait until showtimes (e.g. '12:15PM') have rendered on the ticketing site."""
    try:
        page.wait_for_function(r"() => /\d{1,2}:\d\d\s?[AP]M/.test(document.body.innerText)", timeout=ms)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(1500)


def _ff_parse_calendar(text: str, w: Window):
    lines = [l.strip() for l in text.split("\n")]
    lines = [l for l in lines if l and l != ","]
    rows, day, mode = [], None, None
    for i, ln in enumerate(lines):
        m = re.match(rf"^{WD} (\d{{1,2}}) (\w+) (\d{{4}})$", ln)           # month grid: "Tuesday 24 November 2026"
        if m:
            day, mode = dt.date(int(m.group(3)), month_num(m.group(2)), int(m.group(1))), "grid"
            continue
        m = re.match(rf"^{WD}, (\w+) (\d{{1,2}}), (\d{{4}})$", ln)         # list view: "Wednesday, November 25, 2026"
        if m:
            day, mode = dt.date(int(m.group(3)), month_num(m.group(1)), int(m.group(2))), "list"
            continue
        if day and re.match(r"^\d{1,2}:\d\d\s?[AP]M$", ln, re.I):
            raw = lines[i - 1] if mode == "grid" else (lines[i + 1] if i + 1 < len(lines) else "")
            oc = bool(re.search(r"-\s*(open captions|oc)\s*$", raw, re.I))
            raw = re.sub(r"\s*-\s*(open captions|oc)\s*$", "", raw, flags=re.I)
            rows.append((day, raw, parse_time(ln), oc))
    return rows


# ================================================================== Metrograph
def metrograph(w: Window, ctx):
    url = "https://metrograph.com/nyc/"
    try:
        html = get(url)
        if "calendar-list-day" not in html:
            raise RuntimeError("calendar not in static HTML")
    except RuntimeError:
        html = browser_html(ctx, url)
    s = soup(html)
    out, closed = [], []
    for day in s.select(".calendar-list-day"):
        try:
            d = dt.date.fromisoformat(day.get("id", "").replace("calendar-list-day-", ""))
        except ValueError:
            continue
        if d not in w:
            continue
        items = day.select(".item")
        if not items:
            txt = day.get_text(" ", strip=True)
            if re.search(r"closed", txt, re.I):
                closed.append({"theater": "metrograph", "date": d.isoformat(), "note": txt[:90]})
            continue
        for it in items:
            a = it.select_one("a.title")
            if not a:
                continue
            meta = it.select_one(".film-metadata")
            fmt = meta.get_text(strip=True).split("/")[-1].strip() if meta else ""
            note = ""
            for extra in it.find_all("div", recursive=False):
                cls = " ".join(extra.get("class", []))
                if any(c in cls for c in ("film-metadata", "showtimes")):
                    continue
                t = extra.get_text(" ", strip=True)
                if not t:
                    continue
                m = re.search(r"on \w+day, (\w+) (\d{1,2})", t)
                if m and not (month_num(m.group(1)) == d.month and int(m.group(2)) == d.day):
                    continue          # this note belongs to a different date of the run
                note = re.sub(r"\s*on \w+day, \w+ \d{1,2}(st|nd|rd|th)?", "", t)
            times = [(parse_time(x.get_text()), "") for x in it.select(".showtimes a")]
            title = re.sub(r"\s*\[(4K DCP|35mm)\]\s*$", "", a.get_text(strip=True))
            parts = [p.strip() for p in meta.get_text(strip=True).split("/")] if meta else []
            yr = next((p for p in parts if re.fullmatch(r"(18|19|20)\d\d", p)), "")
            out.append(Screening("metrograph", d, title, [t for t in times if t[0] is not None], fmt, note, a["href"],
                                 yr, parts[0] if parts and not re.search(r"\d", parts[0]) else ""))
    return out, closed


# ============================================================ Lincoln Center
def _flc_credits(html: str):
    """(year, director) from the details list on a film page: 'DIRECTOR Howard Hawks YEAR 1932 COUNTRY U.S.'"""
    text = re.sub(r"\s+", " ", soup(html).get_text(" "))
    m = re.search(r"\bDIRECTORS? (.{2,120}?) (?:YEAR|COUNTRY|RUNTIME)\b", text)
    y = re.search(r"\bYEAR ((?:18|19|20)\d\d) (?:COUNTRY|RUNTIME)\b", text)
    return (y.group(1) if y else ""), (m.group(1).strip() if m else "")


def filmlinc(w: Window, ctx):
    api = "https://api.filmlinc.org/showtimes"
    try:
        data = get(api, json=True, headers={"Origin": "https://www.filmlinc.org", "Referer": "https://www.filmlinc.org/"})
    except RuntimeError:
        page = ctx.new_page()
        page.goto("https://www.filmlinc.org/now-playing/", wait_until="domcontentloaded", timeout=60000)
        data = page.evaluate("async u => (await fetch(u)).json()", api)
        page.close()
    groups = defaultdict(list)
    for f in data.get("films", []):
        for s in f.get("showtimes") or []:
            d = dt.date.fromisoformat(s["date"])
            if d not in w:
                continue
            venue = (s.get("venue") or "").replace(" Theater", "")
            tag = "OC" if s.get("openCaptions") else ""
            groups[(d, f["title"], venue, f.get("slug", ""))].append((parse_time(s["time"]), tag))
    credits = {}                        # the API has titles only; each film's page has its director and year
    for slug in sorted({k[3] for k in groups if k[3]}):
        try:
            credits[slug] = _flc_credits(get(f"https://www.filmlinc.org/films/{slug}/", tries=1, pause=0.5))
        except RuntimeError:
            continue
    return [Screening("filmlinc", d, t, sorted(ts), "", v, f"https://www.filmlinc.org/films/{slug}/" if slug else
                      "https://www.filmlinc.org/now-playing/", *credits.get(slug, ("", ""))) for (d, t, v, slug), ts in groups.items()], []


# ================================================================= IFC Center
def ifc(w: Window, ctx):
    site = "https://www.ifccenter.com"
    home = soup(get(site + "/"))
    slugs = sorted({a["href"].split("/films/")[1].split("/")[0] for a in home.select('a[href*="/films/"]')
                    if a["href"].split("/films/")[1].split("/")[0]})
    seen = set()
    out = defaultdict(list)
    meta = {}
    for slug in slugs:
        url = f"{site}/films/{slug}/"
        try:
            s = soup(get(url, pause=0.5))
        except RuntimeError:
            continue
        h1 = s.select_one("h1")
        title = h1.get_text(" ", strip=True) if h1 else slug.replace("-", " ").title()
        text = re.sub(r"\s+", " ", s.get_text(" "))
        m = re.search(r"Format (.+?) (Distributor|Director|Country|Language|Cast|Year|Running)", text)
        fmt = m.group(1).strip() if m else ""
        ym = re.search(r"\bYear ((?:18|19|20)\d\d)\b", text)
        dl = next((b.parent for b in s.select("li > strong") if b.get_text(strip=True) in ("Director", "Directors")), None)
        director = re.sub(r"^Directors?\s*", "", dl.get_text(" ", strip=True)) if dl else ""   # not the "Director Shirts" menu
        notes = {}
        for li in s.select(".schedule-list > li"):
            strong = li.select_one(".details strong")
            dm = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w* (\d{1,2})", strong.get_text() if strong else "")
            if not dm:
                continue
            d = infer_date(month_num(dm.group(1)), int(dm.group(2)), w)
            spans = li.select(".times span")
            if not spans:   # "Special guests" list: a note for that date
                p = li.select_one(".details p")
                if p:
                    notes[d] = p.get_text(" ", strip=True).rstrip("! ")
                continue
            for sp in spans:
                t = parse_time(sp.get_text())
                if t is not None and d in w:
                    out[(slug, d)].append((t, ""))
                    seen.add((slug, d, t))
        meta[slug] = (title, fmt, url, notes, ym.group(1) if ym else "", director[:80])
    # this week's grid on the homepage (covers films whose pages omit the current week)
    for day in home.select(".daily-schedule"):
        h3 = day.select_one("h3")
        dm = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w* (\d{1,2})", h3.get_text() if h3 else "")
        if not dm:
            continue
        d = infer_date(month_num(dm.group(1)), int(dm.group(2)), w)
        if d not in w:
            continue
        for li in day.select(":scope > ul > li"):
            a = li.select_one(".details h3 a")
            if not a:
                continue
            slug = a["href"].split("/films/")[1].split("/")[0]
            meta.setdefault(slug, (a.get_text(strip=True), "", a["href"], {}, "", ""))
            for t_el in li.select(".times a"):
                t = parse_time(t_el.get_text())
                if t is not None and (slug, d, t) not in seen:
                    out[(slug, d)].append((t, ""))
                    seen.add((slug, d, t))
    res = []
    for (slug, d), times in out.items():
        title, fmt, url, notes, yr, director = meta[slug]
        res.append(Screening("ifc", d, title, sorted(set(times)), fmt, notes.get(d, ""), url, yr, director))
    return res, []


# ======================================================================= MoMA
MOMA_JS = r"""
async (endIso) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const months = {Jan:0,Feb:1,Mar:2,Apr:3,May:4,Jun:5,Jul:6,Aug:7,Sep:8,Oct:9,Nov:10,Dec:11};
  const lastDay = () => { const hs = [...document.querySelectorAll('a[href*="/calendar/events/"]')]
      .map(e => (e.closest('ul')?.parentElement?.previousElementSibling?.innerText || '').replace(/\s+/g,' ').trim());
      return hs.length ? hs[hs.length-1] : '' };
  for (let i = 0; i < 45; i++) {
    const b = [...document.querySelectorAll('button')].find(b => /show more events/i.test(b.innerText));
    if (!b) break;
    const m = lastDay().match(/(\w{3}) (\d+)$/);
    if (m) { const now = new Date(); let d = new Date(now.getFullYear(), months[m[1]], +m[2]);
             if (d < new Date(now.getFullYear(), now.getMonth()-6, 1)) d.setFullYear(d.getFullYear()+1);
             if (d.toISOString().slice(0,10) > endIso) break; }
    const before = document.querySelectorAll('a[href*="/calendar/events/"]').length;
    b.click();
    for (let k = 0; k < 20; k++) { await sleep(500); if (document.querySelectorAll('a[href*="/calendar/events/"]').length > before) break; }
    await sleep(800);
  }
  return [...document.querySelectorAll('a[href*="/calendar/events/"]')].map(e => ({
    day: (e.closest('ul')?.parentElement?.previousElementSibling?.innerText || '').replace(/\s+/g,' ').trim(),
    ps: [...e.querySelectorAll('p')].map(p => p.innerText.replace(/\s+/g,' ').trim()),
    href: e.getAttribute('href') }));
}
"""

MOMA_FMT_JS = r"""
async (ids) => { const out = {}; const sleep = ms => new Promise(r => setTimeout(r, ms));
  for (const id of ids) {
    try { const r = await fetch('/calendar/events/' + id, {credentials: 'same-origin'});
          const t = (await r.text()).replace(/<script[\s\S]*?<\/script>/g,'').replace(/<[^>]+>/g,' ');
          out[id] = r.ok ? [...new Set((t.match(/\b(35mm|16mm|70mm|DCP|4K|digital)\b/gi) || []).map(x => x.toLowerCase()))] : []; }
    catch (e) { out[id] = []; }
    await sleep(400);
  }
  return out; }
"""


def _moma_format(hits):
    films = [f for f in ("70mm", "35mm", "16mm") if f in hits]
    if films:
        return "/".join(films)
    if "4k" in hits and "dcp" in hits:
        return "4K DCP"
    if "dcp" in hits:
        return "DCP"
    if "4k" in hits:
        return "4K"
    return "Digital" if "digital" in hits else ""


def moma(w: Window, ctx):
    page = ctx.new_page()
    url = "https://www.moma.org/calendar/?happening_filter=Films&locale=en&location=both"
    found = False
    for attempt in range(2):
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_selector('a[href*="/calendar/events/"]', timeout=30000)
            found = True
            break
        except Exception:  # noqa: BLE001
            page.wait_for_timeout(5000)
    if not found:
        title = page.title()
        snippet = re.sub(r"\s+", " ", page.inner_text("body"))[:160]
        page.close()
        raise RuntimeError(f"calendar never loaded (page title: {title!r}; page starts: {snippet!r})")
    page.wait_for_timeout(1500)
    rows = page.evaluate(MOMA_JS, w.end.isoformat())
    parsed, ids = [], set()
    for r in rows:
        m = re.search(r"(\w{3}) (\d{1,2})$", r["day"])
        if not m or not r["ps"]:
            continue
        d = infer_date(month_num(m.group(1)), int(m.group(2)), w)
        if d not in w:
            continue
        ps = r["ps"]
        title = ps[0]
        tm = re.match(r"^(.*?)\. ((?:19|20)\d\d)\. (?:Written and directed|Directed) by (.*)$", title)
        hint_y, hint_d = "", ""
        if tm:
            title = f"{tm.group(1)} ({tm.group(2)}, {tm.group(3)})"
            hint_y, hint_d = tm.group(2), tm.group(3).split(",")[0].strip()
        t = parse_time(ps[1]) if len(ps) > 1 else None
        venue = next((p for p in ps if p.startswith("MoMA") or p.startswith("Education")), "").replace("MoMA, ", "")
        extra = [p for p in ps[2:] if p != venue and not p.startswith("Film") and not p.startswith("MoMA")]
        note = " · ".join([venue] + extra) if venue else " · ".join(extra)
        eid = r["href"].rstrip("/").split("/")[-1]
        ids.add(eid)
        parsed.append((d, title, t, note, eid, hint_y, hint_d))
    fmts = page.evaluate(MOMA_FMT_JS, sorted(ids)) if ids else {}
    page.close()
    if ids and not any(fmts.values()):
        WARNINGS.append("MoMA: showtimes collected, but none of the event pages returned a format.")
    last = max((p[0] for p in parsed), default=None)
    if last and (w.end - last).days > 3:
        WARNINGS.append(f"MoMA: listings stop at {last:%b %-d}; the 'Show more events' loading may have stalled.")
    groups = defaultdict(list)
    for d, title, t, note, eid, hy, hd in parsed:
        if t is not None:
            groups[(d, title, note, eid, hy, hd)].append((t, ""))
    return [Screening("moma", d, title, sorted(set(ts)), _moma_format(fmts.get(eid, [])), note,
                      f"https://www.moma.org/calendar/events/{eid}", hy, hd)
            for (d, title, note, eid, hy, hd), ts in groups.items()], []


# ======================================================================= Roxy
def roxy(w: Window, ctx):
    url = "https://www.roxycinemanewyork.com/now-showing/"
    try:
        html = get(url)
        if "detailed-screening__card" not in html:
            raise RuntimeError("cards not in static HTML")
    except RuntimeError:
        html = browser_html(ctx, url, 4000)
    s = soup(html)
    groups = defaultdict(list)
    for c in s.select(".detailed-screening__card"):
        when = c.get("data-datetime", "")
        try:
            start = dt.datetime.fromisoformat(re.sub(r"\.\d+", "", when).replace("-0500", "-05:00").replace("-0400", "-04:00"))
        except ValueError:
            continue
        start = start.astimezone(NY)
        d = start.date()
        if d not in w:
            continue
        raw = c.select_one(".detailed-screening__title").get_text(" ", strip=True)
        link = c.select_one("a.cta--text-link")
        fmt, notes = "", []
        mm = re.search(r"-\s*(35|70|16)\s*MM", raw, re.I)
        if mm:
            fmt = f"{mm.group(1)}mm"
        title = raw
        if re.search(r"\|\s*shot by", title, re.I):
            notes.append("Shot By... series")
        title = re.sub(r"\s*\|\s*shot by\.*\s*", " ", title, flags=re.I)
        wm = re.search(r"\bwith ([A-Z][\w .'-]+)$", re.sub(r"\s*-\s*(35|70|16)\s*MM", "", title, flags=re.I), re.I)
        if wm:
            notes.append("With " + smart_title(wm.group(1)))
            title = title[:title.lower().rfind(" with ")]
        if re.search(r"\+\s*Q&A", title, re.I):
            notes.append("Q&A")
        title = re.sub(r"\s*\+\s*Q&A", "", title, flags=re.I)
        title = re.sub(r"\s*-\s*(35|70|16)\s*MM", "", title, flags=re.I)
        title = re.sub(r"\s+by abbas kiarostami$", "", title, flags=re.I).strip(" -|")
        info = c.select_one(".detailed-screening__info")        # "Drama | 2026 | 164MIN"
        ym = re.search(r"\|\s*((?:18|19|20)\d\d)\s*(?:\||$)", info.get_text(" ", strip=True)) if info else None
        groups[(d, smart_title(title), fmt, " · ".join(notes), link["href"] if link else url, ym.group(1) if ym else "")].append(
            (start.hour * 60 + start.minute, ""))
    return [Screening("roxy", d, t, sorted(ts), f, n, u, y) for (d, t, f, n, u, y), ts in groups.items()], []


# ======================================================================= MoMI
def momi(w: Window, ctx):
    base = ("https://movingimage.org/events/list/?tribe_filterbar_category_custom%5B0%5D=253"
            "&tribe_filterbar_category_custom%5B1%5D=230&ical=1")
    feeds = [base] + [base + f"&tribe-bar-date={(w.start + dt.timedelta(days=k)).isoformat()}"
                      for k in range(7, (w.end - w.start).days + 1, 7)]
    texts = []
    for u in feeds:
        try:
            texts.append(get(u))
        except RuntimeError:
            page = ctx.new_page()
            page.goto("https://movingimage.org/events/list/", wait_until="domcontentloaded", timeout=60000)
            texts.append(page.evaluate("async u => (await fetch(u)).text()", u))
            page.close()
    seen, groups = set(), defaultdict(list)
    for t in texts:
        t = re.sub(r"\r?\n[ \t]", "", t)
        for ev in t.split("BEGIN:VEVENT")[1:]:
            def g(k):
                m = re.search(rf"\n{k}[^:\n]*:(.*)", ev)
                return m.group(1).strip() if m else ""
            if "screening" not in g("CATEGORIES").lower():
                continue
            ds = g("DTSTART")
            m = re.match(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})", ds)
            if not m:
                continue
            d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            mins = int(m.group(4)) * 60 + int(m.group(5))
            title = g("SUMMARY").replace("\\,", ",").replace("\\;", ";")
            if d not in w or (d, mins, title) in seen:
                continue
            seen.add((d, mins, title))
            desc = g("DESCRIPTION").replace("\\,", ",").replace("\\n", " ")
            note = ""
            pm = re.search(r"\s*\(?\bwith (.+?) in person\)?$", title, re.I)
            if pm:
                note = f"{pm.group(1)} in person"
                title = title[:pm.start()].strip()
            im = re.search(r"\(?(introduced by [^)]+)\)?$", title, re.I)
            if im:
                note = im.group(1)[0].upper() + im.group(1)[1:]
                title = title[:im.start()].strip()
            if not note:
                qm = re.search(r"(Q&A with [^.]{3,60}|introduced by [^.]{3,60})", desc, re.I)
                note = qm.group(1).strip() if qm else ""
            hm = re.search(r"Dir\. ([^.]+?)\. ((?:18|19|20)\d\d)", desc)
            groups[(d, title, find_format(desc), note, g("URL"), hm.group(2) if hm else "", hm.group(1) if hm else "")].append((mins, ""))
    return [Screening("momi", d, t, sorted(ts), f, n, u, y, dr) for (d, t, f, n, u, y, dr), ts in groups.items()], []


# =================================================================== Angelika
ANGELIKA_JS = r"""
async (args) => {
  const [lastMd, maxDays] = args;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const re = /^(TODAY|TOMORROW|[A-Z]+DAY)\s*,?\s*(\d+\/\d+)$/;
  const dates = () => { const m = new Map(); document.querySelectorAll('.slick-slide:not(.slick-cloned) .wrapper').forEach(w => {
      const t = (w.innerText || '').trim().replace(/\s+/g, ' '); const x = t.match(re); if (x && !m.has(x[2])) m.set(x[2], w) }); return m };
  const out = [];
  for (const md of [...dates().keys()].slice(0, maxDays)) {
    dates().get(md)?.click(); await sleep(2800);
    document.querySelectorAll('.movie-details-section-new').forEach(b => {
      const a = b.querySelector('h3 a'); const sw = b.querySelector('.session-wrapper'); if (!a || !sw) return;
      let label = ''; const times = [];
      sw.innerText.split('\n').map(s => s.trim()).filter(Boolean).forEach(l => {
        if (/^\d{1,2}:\d\d [AP]M$/.test(l)) times.push([l, label]); else label = l; });
      out.push({md, title: a.innerText.trim(), href: a.href, times});
    });
    if (md === lastMd) break;
  }
  return out;
}
"""


def _angelika_directors(payload) -> dict[str, str]:
    """{page slug: director} from the film list the now-playing page loads (nested by section, so search it all)."""
    out, todo = {}, [payload]
    while todo:
        o = todo.pop()
        if isinstance(o, dict):
            if o.get("movieSlug") and o.get("director"):
                out[o["movieSlug"]] = str(o["director"]).strip()
            todo += o.values()
        elif isinstance(o, list):
            todo += o
    return out


def _angelika(theater: str, url: str, w: Window, ctx):
    page = ctx.new_page()
    film_lists = []
    page.on("response", lambda r: film_lists.append(r) if "/films?" in r.url else None)
    page.set_default_timeout(300000)
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector(".slick-slide .wrapper", timeout=30000)
    page.wait_for_timeout(2000)
    rows = page.evaluate(ANGELIKA_JS, [f"{w.end.month}/{w.end.day}", len(w.dates()) + 1])
    directors = {}
    for r in film_lists:
        try:
            directors.update(_angelika_directors(r.json()))
        except Exception:  # noqa: BLE001
            continue                    # only a poster hint; showtimes don't depend on it
    page.close()
    groups = defaultdict(list)
    for r in rows:
        mo, da = map(int, r["md"].split("/"))
        d = infer_date(mo, da, w)
        if d not in w:
            continue
        title = re.sub(r"\s+IN (35|70)MM$", "", r["title"], flags=re.I)
        title_fmt = (re.search(r"IN (35|70)MM$", r["title"], re.I) or [None, None])[1]
        labelled = any(re.search(r"(35|70)MM", lab, re.I) for _, lab in r["times"])
        for t, label in r["times"]:
            L = label.upper()
            fm = re.search(r"(35|70)MM", L)
            fmt = f"{fm.group(1)}mm" if fm else (f"{title_fmt}mm" if title_fmt and not labelled else "")
            tag, note = "", ""
            if "OPEN CAPTION" in L:
                tag = "OC"
            elif "SUBTITLE" in L:
                note = "English subtitles"
            elif "Q&A" in L:
                tag = "Q&A"
            elif L and not fm:
                note = smart_title(label)
            groups[(d, smart_title(title), fmt, note, r["href"])].append((parse_time(t), tag))
    return [Screening(theater, d, t, sorted(set(ts)), f, n, u, "", directors.get(u.rstrip("/").split("/")[-1], ""))
            for (d, t, f, n, u), ts in groups.items()], []


def angelika(w: Window, ctx):
    return _angelika("angelika", "https://angelikafilmcenter.com/nyc/now-playing", w, ctx)


def villageeast(w: Window, ctx):
    return _angelika("villageeast", "https://angelikafilmcenter.com/villageeast/now-playing", w, ctx)


SOURCES = {"paris": paris, "filmforum": filmforum, "metrograph": metrograph, "filmlinc": filmlinc, "ifc": ifc,
           "moma": moma, "roxy": roxy, "momi": momi, "angelika": angelika, "villageeast": villageeast}
