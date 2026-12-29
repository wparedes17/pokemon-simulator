"""Static game data (data/dex.json) and paths."""
import json, os, re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORMAT = os.environ.get("CHAMPS_FORMAT", "singles")
DATA = Path(os.environ.get("CHAMPS_DATA", ROOT / "data"))
if FORMAT == "doubles": DATA = DATA / "doubles"       # each format keeps its own stats, team, model and matches

@lru_cache(maxsize=100000)
def tid(name):
    return re.sub("[^a-z0-9]", "", name.lower())

_d = json.loads((ROOT / "data" / "dex.json").read_text(encoding="utf-8"))
SPECIES, MOVES, ITEMS, NATURES, TYPES = (_d[k] for k in ("species", "moves", "items", "natures", "types"))
STATS = ("hp", "atk", "def", "spa", "spd", "spe")

def species(name):
    s = SPECIES.get(tid(name))
    if s is None:
        import difflib
        near = difflib.get_close_matches(tid(name), SPECIES, 3)
        raise KeyError(f"Unknown Pokemon '{name}'. Close: {[SPECIES[n]['name'] for n in near]}")
    return s

def effectiveness(move_type, def_types):
    e = 1.0
    for t in def_types:
        e *= TYPES.get(move_type, {}).get(t, 1)
    return e
