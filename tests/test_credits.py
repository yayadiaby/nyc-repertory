"""Offline checks for the director/year hints read from theater pages. Run: python tests/test_credits.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import sources  # noqa: E402

CASES = [
    (sources._ff_credits, '<div class="copy"><p><strong>U.K., 1967<br/>\nDirected by Joseph Losey<br/>\nApprox. 105 min.</strong></p></div>',
     ("1967", "Joseph Losey")),
    (sources._ff_credits, '<div class="urgent"><p>DIRECTED BY PAWEŁ PAWLIKOWSKI<br/>STARRING X</p></div>', ("", "PAWEŁ PAWLIKOWSKI")),
    (sources._ff_credits, '<div class="copy"><p>Germany/U.S., 2022<br/>Written, directed, produced, and edited by Brett Morgen</p></div>',
     ("2022", "Brett Morgen")),
    (sources._ff_credits, '<div class="copy"><p>WINNER, 2026 CANNES FILM FESTIVAL</p></div>', ("", "")),
    (sources._flc_credits, "<p>DIRECTOR</p><p>Howard Hawks</p><p>YEAR</p><p>1932</p><p>COUNTRY</p><p>U.S.</p>", ("1932", "Howard Hawks")),
    (sources._flc_credits, "<p>DIRECTOR A / B YEAR 1936-46 / 2009 COUNTRY France</p>", ("", "A / B")),
    (sources._angelika_directors, {"nowShowing": {"data": {"movies": [{"movieSlug": "the-debut", "director": "Jesse Eisenberg"}]}}},
     {"the-debut": "Jesse Eisenberg"}),
]
for fn, given, want in CASES:
    got = fn(given)
    if got != want:
        raise AssertionError(f"{fn.__name__}: {got} != {want}")
print(f"all {len(CASES)} credits checks passed")
