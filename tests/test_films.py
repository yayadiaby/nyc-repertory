"""Offline checks for the TMDB film matching. Run: python tests/test_films.py"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import films  # noqa: E402

ok = 0


def check(cond, msg):
    global ok
    if not cond:
        raise AssertionError(msg)
    ok += 1


# ---- title cleanup
check(films.clean_title("Hadí jed (Serpent’s Poison) (1981, František Vláčil)") == ("Hadí jed", "Serpent’s Poison", "1981"),
      films.clean_title("Hadí jed (Serpent’s Poison) (1981, František Vláčil)"))
check(films.clean_title("Medea (1988)") == ("Medea", "", "1988"), films.clean_title("Medea (1988)"))
check(films.clean_title("14th (Open Captioning)") == ("14th", "", ""), films.clean_title("14th (Open Captioning)"))
check(films.clean_title("Film Forum Jr.: Pinocchio")[0] == "Pinocchio", "prefix")
check(films.clean_title("Essential Cinema: The General")[0] == "The General", "prefix 2")
for t in ["Possible Love + Heartbeat", "It's Alive! Michael Sporn", "The Met: Live in HD — Samson et Dalila",
          "Railway Sleepers preceded by A Child Already Knows", "Chicken Shop Date: The Final Series"]:
    check(films.NOT_A_FILM.search(t), f"should skip {t}")
for t in ["The General", "Raise the Red Lantern", "Lost Highway", "Paper Tiger", "Minotaur"]:
    check(not films.NOT_A_FILM.search(t), f"should look up {t}")
check(films.key_of("The Woman in the Window") == films.key_of("woman in the window"), "key")

# ---- matching against a stand-in TMDB
DB = {
    "/search/movie": {
        "the general": [{"id": 961, "title": "The General", "original_title": "The General", "release_date": "1926-12-31", "vote_count": 900},
                        {"id": 9440, "title": "The General", "original_title": "The General", "release_date": "1998-05-29", "vote_count": 120}],
        "lost highway": [{"id": 638, "title": "Lost Highway", "original_title": "Lost Highway", "release_date": "1997-02-21", "vote_count": 3000}],
        "hadí jed": [], "serpent’s poison": [{"id": 77, "title": "Serpent's Poison", "original_title": "Hadí jed", "release_date": "1982-01-01", "vote_count": 5}],
        "paper tiger": [{"id": 5, "title": "Paper Tiger", "original_title": "Paper Tiger", "release_date": "1975-01-01", "vote_count": 20},
                        {"id": 6, "title": "Paper Tiger", "original_title": "Paper Tiger", "release_date": "2026-11-01", "vote_count": 40}],
        "nothing like it": [{"id": 1, "title": "Something Else", "original_title": "Something Else", "release_date": "2001-01-01", "vote_count": 9}],
    },
    "credits": {961: ["Buster Keaton"], 9440: ["John Boorman"], 5: ["Ken Annakin"], 6: ["James Gray"]},
}


class FakeTMDB(films.TMDB):
    def __init__(self):
        self.calls = 0

    def get(self, path, **params):
        self.calls += 1
        if path == "/search/movie":
            res = DB["/search/movie"].get(params["query"].lower(), [])
            if params.get("year"):
                res = [r for r in res if abs(int(r["release_date"][:4]) - int(params["year"])) <= 1] or res
            return {"results": res}
        tid = int(path.split("/")[2])
        crew = [{"job": "Director", "name": n} for n in DB["credits"].get(tid, ["Someone"])]
        if path.endswith("/credits"):
            return {"crew": crew}
        return {"id": tid, "title": f"Film {tid}", "release_date": "1926-01-01", "overview": "x" * 900, "runtime": 75,
                "poster_path": f"/p{tid}.jpg", "credits": {"crew": crew}}


api = FakeTMDB()
check(api.find("The General", "", "", "") == 961, "most-voted when no hints")
check(api.find("The General", "", "1998", "") == 9440, "year hint")
check(api.find("Paper Tiger", "", "", "James Gray") == 6, "director picks between same-name films")
check(api.find("Hadí jed", "Serpent’s Poison", "1981", "") == 77, "english alt title + year within 1")
check(api.find("Nothing Like It", "", "", "") is None, "no confident match")
d = api.details(961)
check(d["poster"] == "/p961.jpg" and d["director"] == "Buster Keaton" and len(d["overview"]) <= 701, d)

# ---- same-name films: the director decides, and a wrong poster is worse than none
DB["/search/movie"].update({
    "fatherland": [{"id": 20, "title": "Fatherland", "original_title": "Fatherland", "release_date": "1994-11-26", "vote_count": 200},
                   {"id": 21, "title": "Fatherland", "original_title": "Fatherland", "release_date": "2026-09-01", "vote_count": 3}],
    "the debut": [{"id": 22, "title": "The Debut", "original_title": "Het debuut", "release_date": "1977-01-01", "vote_count": 9}],
    "solaris": [{"id": 23, "title": "Solaris", "original_title": "Solyaris", "release_date": "1972-03-20", "vote_count": 1800},
                {"id": 24, "title": "Solaris", "original_title": "Solaris", "release_date": "2002-11-27", "vote_count": 1500}],
    "youth": [{"id": 25, "title": "Youth", "original_title": "Youth", "release_date": "2015-05-20", "vote_count": 2000}],
    "youth spring": [{"id": 26, "title": "Youth (Spring)", "original_title": "Qing chun", "release_date": "2023-09-01", "vote_count": 30}],
    "rose": [{"id": 27, "title": "Rose", "original_title": "Rose", "release_date": "2026-04-01", "vote_count": 5}],
})
DB["credits"].update({20: ["Christopher Menaul"], 21: ["Paweł Pawlikowski"], 22: ["Nouchka van Brakel"], 23: ["Andrei Tarkovsky"],
                      24: ["Steven Soderbergh"], 25: ["Paolo Sorrentino"], 26: ["Wang Bing"], 27: ["Markus Schleinzer"]})
check(api.find("Fatherland", "", "", "PAWEŁ PAWLIKOWSKI") == 21, "director beats votes")
check(api.find("Fatherland", "", "2026", "") == 21, "year alone beats votes")
check(api.find("The Debut", "", "", "Jesse Eisenberg") is None, "lone namesake by another director is refused")
check(api.find("Solaris", "", "1976", "Andrei Tarkovsky") == 23, "right director, US release year")
check(api.find("Youth", "Spring", "2023", "Wang Bing") == 26, "parenthesis is part of the title")
check(api.find("Rose", "", "2026", "Someone Misspelt") == 27, "title and year leave one film")
for hint, credit in [("Hong Sangsoo", "Hong Sang-soo"), ("Victor Flemming", "Victor Fleming"), ("Arie and Chuko", "Chuko Esiri"),
                     ("Paul Wegener and Carl Boese", "Carl Boese"), ("NAGISA ÔSHIMA", "Nagisa Ōshima")]:
    check(films.same_director(films.surnames(hint), [credit]), f"{hint} = {credit}")
check(not films.same_director(films.surnames("David Lean"), ["David Lynch"]), "first names don't count")
for raw, want in [("Blade Runner: The Final Cut", "Blade Runner"), ("Miami Vice: Director's Final Cut", "Miami Vice"),
                  ("The Odyssey in 70mm", "The Odyssey"), ("Halle Lindholm selects You, the Living", "You, the Living"),
                  ("The Room - with Tommy Wiseau in Person", "The Room")]:
    check(films.clean_title(raw)[0] == want, films.clean_title(raw))

# ---- enrich: cache reuse, skips, overrides, rows get film keys
films.TMDB = lambda key: api            # use the stand-in inside enrich
os.environ["TMDB_API_KEY"] = "test"
films.OVERRIDES = Path("/tmp/film_overrides_test.json")
films.OVERRIDES.write_text('{"mouse": null}')
rows = [
    {"title": "Essential Cinema: The General", "_y": "1927", "_dir": "Buster Keaton"},
    {"title": "Lost Highway", "_y": "1997", "_dir": "David Lynch"},
    {"title": "Possible Love + Heartbeat"},
    {"title": "Mouse"},
    {"title": "Lost Highway", "_y": "1997", "_dir": "David Lynch"},
]
warn = []
before = api.calls
out = films.enrich(rows, {}, warn)
check([r["fk"] for r in rows] == ["tmdb:961", "tmdb:638", "t:possible love heartbeat", "t:mouse", "tmdb:638"], [r["fk"] for r in rows])
check(set(out["films"]) == {"tmdb:961", "tmdb:638"} and not warn, out["films"].keys())
check(all("_y" not in r and "_dir" not in r for r in rows), "hints removed")
first_calls = api.calls - before
# second run with the first run's output as "previous": no new lookups
rows2 = [{"title": "Lost Highway", "_y": "1997"}, {"title": "Essential Cinema: The General", "_y": "1927"}]
before = api.calls
films.enrich(rows2, out, warn)
check(api.calls == before and rows2[0]["fk"] == "tmdb:638", f"cache should avoid calls ({api.calls - before})")
# an old match made without a director is looked up again once the theater's director is known
stale = {"films": {"tmdb:20": {"id": 20}}, "film_lookups": {"fatherland": {"id": 20, "checked": "2026-12-03"}}}
rows4 = [{"title": "Fatherland", "_dir": "Pawel Pawlikowski"}]
out4 = films.enrich(rows4, stale, warn)
check(rows4[0]["fk"] == "tmdb:21" and set(out4["films"]) == {"tmdb:21"}, rows4)
out4["film_lookups"]["fatherland"] = {"id": 20, "checked": "2026-12-03"}
rows5 = [{"title": "Fatherland"}]
films.enrich(rows5, out4, warn)
check(rows5[0]["fk"] == "tmdb:21", "director missing for a day: the confirmed match is kept")
# no key: keeps earlier matches, no calls, no crash
os.environ.pop("TMDB_API_KEY")
rows3 = [{"title": "Lost Highway", "_y": "1997"}]
films.enrich(rows3, out, warn)
check(rows3[0]["fk"] == "tmdb:638", "works without a key using earlier matches")
print(f"all {ok} film checks passed ({first_calls} stand-in TMDB calls on the first run)")
