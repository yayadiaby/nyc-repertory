"""Attach film details (poster, description, director, year, runtime) from TMDB to each screening.

* Runs inside the collector. Needs the TMDB_API_KEY secret; without it the site simply shows no posters.
* Each theater's director and year hints pick between films that share a title. If they rule out every candidate,
  the listing gets no poster rather than a wrong one.
* Only titles not seen before are looked up: earlier matches are reused from the previously published data,
  and misses are retried once a week.
* Listings that aren't a single film (double features, shorts programs, live events) are skipped on purpose.
* Wrong match? Add the title to collector/film_overrides.json: {"the general": 961} forces a TMDB id,
  {"some event": null} turns the lookup off for that title.
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import os
import re
import time
import unicodedata
from pathlib import Path

import requests

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"
OVERRIDES = Path(__file__).with_name("film_overrides.json")
RETRY_MISSES_AFTER_DAYS = 7

# listings that are programmes or events rather than one film
NOT_A_FILM = re.compile(
    r"\s\+\s|preceded by|\bshorts?\b|\bprogram\b|\bpgm\b|\bseries\b|it[’']s alive|"
    r"\bconversation\b|\blive\b|book (release|signing)|launch screening|chicken shop date|royal ballet|"
    r"the met:|carnegie hall|after dark|\bq&a\b|sing-?along|marathon|trailer|screen tests", re.I)
PREFIXES = re.compile(
    r"^(?:film forum jr\.?:|ace presents:|asc presents:|cinema tehran presents:|essential cinema:|ec:|"
    r"jollof films presents|saturday afternoon cartoons:|art cinema for tots:|prime time film screening:|"
    r"open art space films:|family films:|michael mann's|[\w .'’-]{2,40}? (?:presents|selects)\b:?)\s*", re.I)


def ascii_fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def key_of(s: str) -> str:
    s = ascii_fold(s).lower().replace("’", "'").replace("&", " and ")
    s = re.sub(r"^(the|a|an|le|la|les|il|el)\s+", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def clean_title(raw: str) -> tuple[str, str, str]:
    """('Hadí jed (Serpent's Poison) (1981, František Vláčil)') -> search title, english alt, year."""
    t = re.sub(r"\((open caption(ing|s)?|4k dcp|35mm|70mm|in 35mm|[^)]*restoration)\)", "", raw, flags=re.I)
    t = re.sub(r"\s*\[[^\]]*\]", "", t)
    t = re.sub(r":\s*(the\s+)?(final|director[’']s(\s+final)?)\s+cut\s*$", "", t, flags=re.I)
    year = ""
    m = re.search(r"\(((?:18|19|20)\d\d)(?:,[^)]*)?\)\s*$", t)
    if m:
        year, t = m.group(1), t[:m.start()]
    t = re.sub(r"\s+in (35|70)mm$|\s+-\s+with .+ in person$", "", t, flags=re.I)
    t = PREFIXES.sub("", t).strip(" -:")
    alt = ""
    m = re.search(r"\(([^)]+)\)\s*$", t)          # "Postřižiny (Cutting It Short)" -> try both
    if m and not re.fullmatch(r"\d{4}", m.group(1)):
        alt, t = m.group(1).strip(), t[:m.start()].strip()
    return t.strip(), alt, year


def surnames(director: str) -> set[str]:
    """'Paul Wegener and Carl Boese' -> {'wegener', 'boese'}"""
    people = re.split(r"\s*(?:,|/|&|\band\b)\s*", ascii_fold(director), flags=re.I)
    words = [re.findall(r"[a-z0-9]+", p.lower()) for p in people]
    return {w[-1] for w in ([x for x in w if x not in ("jr", "sr")] for w in words) if w}


def same_director(wanted: set[str], names: list[str]) -> bool:
    """True if any wanted surname appears in the credited names (small spelling differences allowed)."""
    have = {x for n in names for x in re.findall(r"[a-z0-9]+", ascii_fold(n).lower())}
    have |= {re.sub(r"[^a-z0-9]", "", w) for n in names for w in ascii_fold(n).lower().split()}   # "Sang-soo" = "Sangsoo"
    return any(w in have or (len(w) >= 5 and difflib.get_close_matches(w, have, n=1, cutoff=0.85)) for w in wanted)


class TMDB:
    def __init__(self, key: str):
        self.key = key
        self.s = requests.Session()
        self.calls = 0

    def get(self, path: str, **params):
        params["api_key"] = self.key
        for attempt in range(3):
            r = self.s.get(API + path, params=params, timeout=20)
            self.calls += 1
            if r.status_code == 429:
                time.sleep(2 + attempt * 2)
                continue
            r.raise_for_status()
            time.sleep(0.05)
            return r.json()
        r.raise_for_status()

    def details(self, tmdb_id: int) -> dict:
        d = self.get(f"/movie/{tmdb_id}", append_to_response="credits")
        directors = [c["name"] for c in d.get("credits", {}).get("crew", []) if c.get("job") == "Director"]
        overview = (d.get("overview") or "").strip()
        if len(overview) > 700:
            overview = overview[:700].rsplit(" ", 1)[0] + "…"
        return {"id": d["id"], "title": d.get("title") or d.get("original_title"),
                "year": (d.get("release_date") or "")[:4], "director": ", ".join(directors[:3]),
                "overview": overview, "runtime": d.get("runtime") or 0,
                "poster": d.get("poster_path") or "", "url": f"https://www.themoviedb.org/movie/{d['id']}"}

    def find(self, title: str, alt: str, year: str, director: str) -> int | None:
        """Best TMDB id for a theater listing, or None if nothing matches confidently."""
        full = f"{title} {alt}" if alt else ""         # "Youth (Spring)" is one title, not a title and a translation
        wanted = {key_of(x) for x in (title, alt, full) if x}
        seen = {}
        for q in [title, alt, full]:
            if not q:
                continue
            for params in ([{"year": year}] if year else []) + [{}]:
                res = self.get("/search/movie", query=q, include_adult="false", **params).get("results", [])
                for r in res[:10]:
                    seen[r["id"]] = r
                if res and year and not director:
                    break
        same_title = [r for r in seen.values()
                      if {key_of(r.get("title") or ""), key_of(r.get("original_title") or "")} & wanted]

        def years_off(r):
            ry = (r.get("release_date") or "")[:4]
            return abs(int(ry) - int(year)) if year and ry else 0

        votes = lambda r: r.get("vote_count") or 0
        in_year = [r for r in same_title if years_off(r) <= 1]
        names = surnames(director)
        if names:                       # the director settles it, even for a lone candidate (it may be a namesake)
            for r in sorted(same_title, key=lambda r: (years_off(r), -votes(r)))[:8]:
                crew = self.get(f"/movie/{r['id']}/credits").get("crew", [])
                if same_director(names, [c.get("name", "") for c in crew if c.get("job") == "Director"]):
                    return r["id"]
            # no credit matches: trust title + year only if they leave one film; no poster beats a wrong one
            return in_year[0]["id"] if year and len(in_year) == 1 else None
        return max(in_year, key=votes)["id"] if in_year else None


def enrich(rows: list[dict], previous: dict, warnings: list[str]) -> dict:
    """Adds row['fk'] (film key) to rows and returns the films table for data.json."""
    key = os.environ.get("TMDB_API_KEY", "").strip()
    overrides = json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}
    cache = dict(previous.get("film_lookups", {}))        # lookup key -> {"id": int|None, "checked": iso}
    films = dict(previous.get("films", {}))                # "tmdb:123" -> details
    today = dt.date.today()
    api = TMDB(key) if key else None
    misses, errors = 0, 0

    for r in rows:
        title, alt, year = clean_title(r["title"])
        year = year or r.pop("_y", "")
        director = r.pop("_dir", "")
        r.pop("_y", None)
        old_lk = key_of(title) + (f"|{year}" if year else "")
        by = " ".join(sorted(surnames(director)))
        lk = old_lk + (f"|by {by}" if by else "")      # same-name films by different directors are looked up separately
        ov_key = key_of(title)
        if ov_key in overrides:
            tid = overrides[ov_key]
        elif NOT_A_FILM.search(r["title"]) or not title:
            tid = None
        else:
            hit = cache.get(lk)
            if not by:                  # no director today (its page didn't load?): prefer a match a director confirmed
                sure = {v["id"]: v for k, v in cache.items() if k.startswith(old_lk + "|by ") and v.get("id")}
                if len(sure) == 1:
                    hit = next(iter(sure.values()))
            fresh = hit and (hit.get("id") or (today - dt.date.fromisoformat(hit["checked"])).days < RETRY_MISSES_AFTER_DAYS)
            if fresh:
                tid = hit["id"]
            elif api:
                try:
                    tid = api.find(title, alt, year, director)
                except Exception as e:  # noqa: BLE001
                    errors += 1
                    tid = (hit or cache.get(old_lk) or {}).get("id")
                    if errors == 1:
                        warnings.append(f"Film details (TMDB): lookups failing ({type(e).__name__}: {str(e)[:120]}).")
                else:
                    cache[lk] = {"id": tid, "checked": today.isoformat()}
            else:
                tid = (hit or cache.get(old_lk) or {}).get("id")
        if tid:
            fk = f"tmdb:{tid}"
            if fk not in films and api:
                try:
                    films[fk] = api.details(int(tid))
                except Exception:  # noqa: BLE001
                    errors += 1
            if fk in films:
                r["fk"] = fk
                continue
        misses += 1
        r["fk"] = "t:" + key_of(r["title"])

    used = {r["fk"] for r in rows if r["fk"].startswith("tmdb:")}
    print(f"film details: {len(used)} films matched, {misses} listings without a match, "
          f"{api.calls if api else 0} TMDB calls" + ("" if api else " (no TMDB_API_KEY: posters off)"))
    return {"films": {k: v for k, v in films.items() if k in used}, "film_lookups": cache, "img": IMG}
