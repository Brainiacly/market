# /marketmirror/indicators.py
"""Optional economic indicators. Never financial cash-flow adjustments."""
INDICATORS = {"gas": ("Gasoline price change", "GASREGW"),
              "dollar": ("Broad U.S. dollar index change", "DTWEXBGS"),
              "treasury10": ("10-year Treasury yield change", "GS10")}

def change(key, current, previous):
    if key == "treasury10":
        return current - previous  # percentage points, not relative yield
    return current / previous - 1 if previous > 0 else float("nan")
