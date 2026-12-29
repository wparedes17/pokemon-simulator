"""HP points -> percentage. The game shows our HP in points; every module works in percent."""

def number(x, what):
    try: v = float(str(x).strip().rstrip("%").replace(",", "."))
    except ValueError: raise ValueError(f"{what}: '{x}' is not a number") from None
    if not 0 <= v < 1e6: raise ValueError(f"{what} must be zero or more")          # also rejects nan
    return v

def to_percent(remaining, maximum):
    """one decimal; never 0 while some HP is left (0 means fainted), never 100 unless full"""
    r, m = number(remaining, "Remaining HP"), number(maximum, "Max HP")
    if m <= 0: raise ValueError("Max HP must be more than 0")
    if r > m: raise ValueError(f"Remaining HP ({r:g}) is more than the max ({m:g})")
    if r in (0, m): return 100.0 if r else 0.0
    return min(99.9, max(.1, round(100 * r / m, 1)))

def read(h):
    """{'pct': 55} or {'cur': 90, 'max': 180} -> percent"""
    if not isinstance(h, dict): raise ValueError("Missing HP")
    if h.get("cur") not in (None, "") or "max" in h: return to_percent(h.get("cur", ""), h.get("max", ""))
    p = number(h.get("pct", ""), "HP %")
    if p > 100: raise ValueError(f"HP cannot be more than 100% (you typed {p:g})")
    return p if p == 0 else max(.1, round(p, 1))
