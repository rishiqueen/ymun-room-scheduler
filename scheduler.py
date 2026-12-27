"""Deterministic, day-by-day room allocation adapted from the original R script."""
from dataclasses import dataclass, field
from typing import Mapping
import pandas as pd

DAYS = ("thursday", "friday", "saturday", "sunday")
AUDIT_COLS = ["day", "committee", "organ", "delegates", "room", "capacity", "status", "reason"]
class InputError(ValueError):
    pass

@dataclass(frozen=True)
class Rules:
    organ_buildings: Mapping[str, str] = field(default_factory=lambda: {"Specialized": "LC", "Crisis": "WLH"})
    avoid_repeats: bool = True
    rotate_omni: bool = True
    allow_consecutive_omni_fallback: bool = True
    avoid_lc: bool = True
    avoid_wts: bool = True

def normalize(df):
    df = df.copy()
    df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]
    if df.columns.duplicated().any():
        raise InputError("Duplicate column names after normalization.")
    return df.dropna(how="all").reset_index(drop=True)

def require(df, cols, label):
    missing = set(cols) - set(df.columns)
    if missing:
        raise InputError(f"{label}: missing columns: {', '.join(sorted(missing))}")

def names(df, column, label):
    if df[column].isna().any() or df[column].astype(str).str.strip().eq("").any():
        raise InputError(f"{label}: blank {column} in a nonempty row.")
    df[column] = df[column].astype(str).str.strip()
    if df[column].duplicated().any():
        raise InputError(f"{label}: duplicate {column}: {', '.join(df.loc[df[column].duplicated(),column])}")

def numeric(df, col, label, whole=False):
    a = pd.to_numeric(df[col], errors="coerce")
    bad = a.isna() | (a < 0) | (a == float("inf"))
    if whole: bad |= a.mod(1).ne(0)
    if bad.any():
        raise InputError(f"{label}: {col} must contain valid nonnegative {'whole ' if whole else ''}numbers (row {bad[bad].index[0]+2}).")
    df[col] = a.astype(int) if whole else a

def flag(v):
    if pd.isna(v) or str(v).strip() == "": return False
    s = str(v).strip().lower()
    if s in ("true", "yes", "1", "1.0"): return True
    if s in ("false", "no", "0", "0.0"): return False
    raise InputError(f"Unrecognized availability value: {v!r}. Use TRUE/FALSE or 1/0.")

def prepare_committees(df):
    df = normalize(df)
    require(df, ["committee", "number_of_delegates", "organ"], "Committees")
    if df.empty: raise InputError("No committees found.")
    names(df, "committee", "Committees")
    if df.organ.isna().any() or df.organ.astype(str).str.strip().eq("").any():
        raise InputError("Every committee must have an organ.")
    df["organ"] = df.organ.astype(str).str.strip()
    numeric(df, "number_of_delegates", "Committees", whole=True)
    for d in DAYS:
        if d not in df: df[d] = None
        df[d] = df[d].map(lambda v: None if pd.isna(v) or not str(v).strip() else str(v).strip()).astype(object)
    return df

def prepare_rooms(df):
    df = normalize(df)
    require(df, ["room", "capacity", "distance_from_omni"], "Rooms")
    if df.empty: raise InputError("No rooms found.")
    names(df, "room", "Rooms")
    numeric(df, "capacity", "Rooms", whole=True)
    numeric(df, "distance_from_omni", "Rooms")
    return df

def room_pools(rooms, mode="snapshot", daily=None):
    """Snapshot is a single day's flag; weekday mode replaces it, not intersects it."""
    rooms = prepare_rooms(rooms)
    warnings = []
    if mode == "snapshot":
        require(rooms, ["useable?"], "Rooms")
        mask = rooms["useable?"].map(flag)
        if rooms["useable?"].isna().any(): warnings.append("Blank snapshot availability is treated as unavailable.")
        return {d: rooms.loc[mask].copy() for d in DAYS}, warnings
    if mode != "daily": raise InputError("Unknown room availability mode.")
    source = normalize(daily) if daily is not None else rooms.copy()
    require(source, ["room", *DAYS], "Daily availability")
    # Ignore empty separator rows; other rows must identify a room.
    source = source.loc[source.room.notna()].copy().reset_index(drop=True)
    names(source, "room", "Daily availability")
    source = source.set_index("room")
    pools = {}
    for d in DAYS:
        values = rooms.room.map(source[d])
        n = int(values.isna().sum())
        if n: warnings.append(f"{d.title()}: {n} rooms have missing availability and are treated as unavailable.")
        pools[d] = rooms.loc[values.map(flag)].copy()
    extra = set(source.index) - set(rooms.room)
    if extra: warnings.append(f"{len(extra)} availability-sheet rooms have no inventory record and are ignored.")
    return pools, warnings

def empty_days(committees):
    return [d for d in DAYS if committees[d].isna().all()]

def is_omni(room):
    return bool(room and "omni" in room.lower())

def schedule(committees, pools, days, rules=None):
    rules = rules or Rules()
    c = prepare_committees(committees)
    days = list(days)
    if not days or any(d not in DAYS for d in days) or days != [d for d in DAYS if d in days]:
        raise InputError("Choose at least one day in chronological order, without duplicates.")
    if any(not c[d].isna().all() for d in days):
        raise InputError("Only completely empty day columns can be assigned. Existing assignments are preserved.")
    audit = []
    for day in days:
        prior = DAYS[:DAYS.index(day)]
        # Original R pre-sort: capacity then distance; remaining pool: distance then capacity.
        pool = pools[day].sort_values(["capacity", "distance_from_omni"], kind="stable").to_dict("records")
        used = set()
        by_size = c.sort_values("number_of_delegates", kind="stable")
        def assign(row, chosen, status, reason):
            room = chosen["room"] if chosen else None
            if room is not None: used.add(room)
            c.at[row.Index, day] = room
            audit.append(dict(zip(AUDIT_COLS, [day.title(), row.committee, row.organ, row.number_of_delegates,
                room, chosen["capacity"] if chosen else None, status, reason])))
        for organ, building in rules.organ_buildings.items():
            for row in by_size.loc[by_size.organ.eq(organ)].itertuples():
                candidates = [r for r in pool if r["room"] not in used and building in r["room"] and r["capacity"] >= row.number_of_delegates]
                chosen = next(iter(candidates), None)
                assign(row, chosen, "Assigned" if chosen else "Unassigned",
                       f"Required building: {building}" if chosen else f"No available {building} room fits capacity.")
        remaining = list(by_size.loc[~by_size.organ.isin(rules.organ_buildings)].itertuples())
        def history(row):
            return [getattr(row, d) for d in prior if getattr(row, d) is not None]
        def last_omni(row):
            return bool(prior and is_omni(getattr(row, prior[-1])))
        remaining.sort(key=lambda row: (
            -int(last_omni(row)) if rules.rotate_omni else 0,
            -sum(is_omni(r) for r in history(row)) if rules.rotate_omni else 0,
            -row.number_of_delegates))
        for row in remaining:
            past = history(row)
            block = rules.rotate_omni and last_omni(row)
            fits = sorted([r for r in pool if r["room"] not in used and r["capacity"] >= row.number_of_delegates],
                          key=lambda r: (r["distance_from_omni"], r["capacity"]))
            base = [r for r in fits if not (block and is_omni(r["room"]))]
            def wts(r): return rules.avoid_wts and "WTS" in r["room"]
            def lc(r): return rules.avoid_lc and "LC" in r["room"]
            def repeat(r): return rules.avoid_repeats and r["room"] in past
            tiers = [
                ([r for r in base if not (wts(r) or lc(r) or repeat(r))], "Preferred room"),
                ([r for r in base if not (wts(r) or lc(r))], "Previous room allowed"),
                ([r for r in base if not (wts(r) or repeat(r))], "LC allowed"),
                ([r for r in base if not wts(r)], "LC and previous room allowed"),
                (base, "WTS allowed"),
            ]
            if block and rules.allow_consecutive_omni_fallback:
                tiers.append((fits, "Consecutive Omni allowed"))
            chosen = next((rooms[0] for rooms, _ in tiers if rooms), None)
            if not chosen:
                reason = "No remaining available room fits capacity."
                if fits and block: reason = "Only consecutive Omni rooms fit; fallback is disabled."
                assign(row, None, "Unassigned", reason)
                continue
            exceptions = []
            if repeat(chosen): exceptions.append("Repeated room")
            if lc(chosen): exceptions.append("LC fallback")
            if wts(chosen): exceptions.append("WTS fallback")
            if block and is_omni(chosen["room"]): exceptions.append("Consecutive Omni fallback")
            assign(row, chosen, "Fallback" if exceptions else "Assigned", "; ".join(exceptions) or "Preferred room")
    return c.sort_values("committee", kind="stable").reset_index(drop=True), pd.DataFrame(audit, columns=AUDIT_COLS)

def validate_generated(schedule_df, audit, pools, rules):
    """Independent checks of generated assignments; history is not rewritten."""
    for label, group in audit.groupby("day"):
        day = label.lower()
        assigned = group.dropna(subset=["room"])
        if assigned.room.duplicated().any(): raise AssertionError(f"Double booking on {label}")
        pool = pools[day].set_index("room")
        for r in assigned.itertuples():
            if r.room not in pool.index or pool.at[r.room,"capacity"] < r.delegates:
                raise AssertionError(f"Invalid room: {r.room}")
            if r.organ in rules.organ_buildings and rules.organ_buildings[r.organ] not in r.room:
                raise AssertionError("Required building violated.")
            if rules.rotate_omni and not rules.allow_consecutive_omni_fallback and r.organ not in rules.organ_buildings:
                i = DAYS.index(day)
                if i and is_omni(r.room):
                    p = schedule_df.set_index("committee").at[r.committee,DAYS[i-1]]
                    if is_omni(p): raise AssertionError("Consecutive Omni prohibited.")
        actual = schedule_df.set_index("committee")[day]
        for r in group.itertuples():
            if (pd.isna(actual[r.committee]) and pd.isna(r.room)): continue
            if actual[r.committee] != r.room: raise AssertionError("Audit does not match schedule.")
