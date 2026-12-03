"""Film Forum collector against trimmed copies of the real filmforum.org pages (Dec 2, 2026)."""
import datetime as dt, sys
from pathlib import Path
HERE = Path(__file__).parent; sys.path.insert(0, str(HERE.parent / "collector"))
import sources
from common import Window

FX = HERE / "fixtures"
def film(title, details):
    return f'<html><body><h2 class="main-title">{title}</h2><div class="details"><p>{details}</p></div></body></html>'
PAGES = {
    "https://filmforum.org/now_playing": (FX / "ff_now_playing.html").read_text(),
    "https://filmforum.org/coming_soon": (FX / "ff_coming_soon.html").read_text(),
    "https://filmforum.org/events": (FX / "ff_events.html").read_text(),
    "https://filmforum.org/series/rossellini-120": '<html><body><a href="/film/rome-open-city-rossellini-120">ROME</a><a href="/film/the-machine-to-kill-bad-people-rossellini-120">M</a></body></html>',
    "https://filmforum.org/series/rossellini": '<html><body><a href="/film/rome-open-city-rossellini-120">ROME</a></body></html>',
    "https://filmforum.org/series/film-forum-jr.-series-page": '<html><body><a href="/film/the-bells-of-st-marys-ffjr-2026">B</a></body></html>',
    "https://filmforum.org/film/all-of-a-sudden": film("ALL OF A SUDDEN", " "),
    "https://filmforum.org/film/raise-the-red-lantern": film("Zhang Yimou’s RAISE THE RED LANTERN", "MUST END THURSDAY, DECEMBER 3"),
    "https://filmforum.org/film/rome-open-city-rossellini-120": film("ROME, OPEN CITY", "Wednesday, December 2<br>2:20<br>Thursday, December 3<br>8:50 – 35mm<br>Tuesday, December 8<br>2:10 – 35mm<br>Thursday, December 10<br>7:10"),
    "https://filmforum.org/film/the-machine-to-kill-bad-people-rossellini-120": film("THE MACHINE TO KILL BAD PEOPLE", "Wednesday, December 2<br>6:20 – 35mm<br>Thursday, December 3<br>5:10 – 35mm"),
    "https://filmforum.org/film/the-machine-to-kill-bad-people-rossellini-120-rossellini-120": film("THE MACHINE TO KILL BAD PEOPLE", " "),
    "https://filmforum.org/film/the-friends-house-is-here": film("THE FRIEND'S HOUSE IS HERE", "Opens Friday, December 4"),
    "https://filmforum.org/film/the-bells-of-st-marys-ffjr-2026": film("THE BELLS OF ST. MARY'S", "Sunday, December 6<br>11:00"),
    "https://filmforum.org/film/linnocente": film("Luchino Visconti’s L’INNOCENTE", "Friday, December 11 – Thursday, December 17"),
    "https://filmforum.org/film/to-hold-a-mountain": film("TO HOLD A MOUNTAIN", "Opens Wednesday, December 16"),
}
calls = []
def fake_get(url, **kw):
    calls.append(url)
    if url not in PAGES:
        raise RuntimeError("404 " + url)
    return PAGES[url]
sources.get = fake_get

class BlockedCtx:              # the ticketing site turning GitHub away
    def new_page(self): raise RuntimeError("blocked")

w = Window(start=dt.date(2026, 12, 2))
rows, _ = sources.filmforum(w, BlockedCtx())
S = {}
for r in rows:
    for m, tag in r.times:
        S[(r.date.isoformat(), m, r.title)] = (r.fmt, r.note, tag, r.url)

fails = []
def check(name, cond):
    print(("ok  " if cond else "FAIL"), name); cond or fails.append(name)

check("first-run film today is collected", ("2026-12-02", 12*60+15, "All of a Sudden") in S)
check("all three of today's All of a Sudden times", sum(1 for k in S if k[0] == "2026-12-02" and k[2] == "All of a Sudden") == 3)
check("title cleaned from film page (director prefix dropped)", ("2026-12-02", 13*60, "Raise the Red Lantern") in S)
check("'Ends Today!' label not read as a film or time", not any("Ends" in k[2] for k in S))
check("open captions tagged", S.get(("2026-12-03", 18*60+30, "All of a Sudden"), ("",)*3)[2] == "OC")
check("format from film page: Rome Dec 3 is 35mm", S.get(("2026-12-03", 20*60+50, "Rome, Open City"), ("",))[0] == "35mm")
check("series label kept", S.get(("2026-12-02", 14*60+20, "Rome, Open City"), ("", ""))[1] == "Rossellini 120")
check("series dates beyond this week come from the film page (Rome Dec 10)", ("2026-12-10", 19*60+10, "Rome, Open City") in S)
check("duplicate film URL doesn't double a show (Machine Dec 3 5:10 once)", sum(1 for k in S if k[0] == "2026-12-03" and k[1] == 17*60+10) == 1)
check("Film Forum Jr. 11:00 is morning", ("2026-12-06", 11*60, "The Bells of St. Mary’s") in S or ("2026-12-06", 11*60, "The Bells of St. Mary's") in S)
check("11:15 is morning", any(k[0] == "2026-12-06" and k[1] == 11*60+15 for k in S))
fh = [k for k in S if k[2].startswith("The Friend")]
check("opening-day film collected from the weekly tabs", any(k[0] == "2026-12-04" for k in fh))
q = next((v for k, v in S.items() if k[0] == "2026-12-04" and k[1] == 19*60+45), None)
check("Q&A from /events attached to the right show", bool(q) and q[2] == "Q&A" and "Maryam Ataei" in q[1])
intro = next((v for k, v in S.items() if k[0] == "2026-12-06" and k[1] == 15*60+45), None)
check("introduction note attached (no Q&A tag)", bool(intro) and "Introduced" in intro[1] and intro[2] == "")
check("event beyond this week added (To Hold a Mountain Dec 16 7:50 Q&A)", S.get(("2026-12-16", 19*60+50, "To Hold a Mountain"), ("", "", ""))[2] == "Q&A")
te = next((k for k in S if k[0] == "2026-12-15" and k[1] == 18*60), None)
check("series-prefixed event title flipped (Toni Erdmann)", bool(te) and te[2] == "Toni Erdmann" and "Archive Dive" in S[te][1])
check("piano note without a time skipped", not any("Piano" in k[2] or "Sterner" in k[2] for k in S))
check("run dates without times add nothing (L'Innocente)", not any("Innocente" in k[2] for k in S))
check("blocked ticketing site is not an alert", not sources.WARNINGS)
check("every format filled", all(v[0] for v in S.values()))
print(f"{len(S)} showtimes")
if fails: sys.exit(f"{len(fails)} failed")
print("all film forum checks passed")

# --- when the ticketing calendar does load, its later first-run times merge in without duplicates
CAL = """Thursday 3 December 2026
ALL OF A SUDDEN
,
12:15PM
ALL OF A SUDDEN -OPEN CAPTIONS
,
6:30PM
Friday 11 December 2026
L'INNOCENTE
,
12:20PM
Friday 25 December 2026
TROUBLE IN PARADISE - 4K DCP
,
3:10PM"""
class Page:
    def goto(self, *a, **k): pass
    def wait_for_function(self, *a, **k): pass
    def wait_for_timeout(self, *a): pass
    def inner_text(self, sel): return CAL
    def locator(self, sel):
        class L:
            first = None
            def count(self): return 0
        l = L(); l.first = l; return l
    def close(self): pass
class OpenCtx:
    def new_page(self): return Page()
sources.WARNINGS.clear()
rows2, _ = sources.filmforum(w, OpenCtx())
S2 = {(r.date.isoformat(), m, r.title): (r.fmt, tag) for r in rows2 for m, tag in r.times}
check2 = lambda n, c: check("[ticketing open] " + n, c)
check2("no duplicate when a time is in both", sum(1 for k in S2 if k[0] == "2026-12-03" and k[1] == 12*60+15) == 1)
check2("OC kept on the merged show", S2.get(("2026-12-03", 18*60+30, "All of a Sudden"), ("", ""))[1] == "OC")
check2("later first-run time added with the film page's title", ("2026-12-11", 12*60+20, "L’Innocente") in S2 or ("2026-12-11", 12*60+20, "L'Innocente") in S2)
check2("4K DCP read from the ticket title", any(k[0] == "2026-12-25" and v[0] == "4K DCP" for k, v in S2.items()))
if fails: sys.exit(f"{len(fails)} failed")
print("ticketing merge checks passed")
