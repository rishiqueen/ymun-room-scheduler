import hashlib
import re
import pandas as pd
import streamlit as st
from scheduler import (
    DAYS,
    Rules,
    InputError,
    prepare_committees,
    room_pools,
    empty_days,
    schedule,
    validate_generated,
)
from workbook import load_workbook, export_workbook

# Building distances from the original Room Tester inventory.
# Extend this table when new venues become permanent.
BUILDING_DISTANCES = {
    "OMNI": 0,
    "PH": 5,
    "WALL53": 6,
    "LC": 7,
    "WLH": 8,
    "WALL81": 9,
    "SSS": 10,
    "DL": 11,
    "DAVIES": 11,
    "ML": 11,
    "HLH17": 13,
    "WTS": 17,
}
DIST = "Distance from Omni"


def assign_distances(frame):
    """Use supplied distances first, then fill gaps by building."""
    rooms = frame.copy()
    buildings = (
        rooms["Room"].fillna("").astype(str).str.strip().str.upper().str.split(r"[\s-]+").str[0]
    )
    if DIST not in rooms:
        rooms[DIST] = None
    values = rooms[DIST].replace(r"^\s*$", None, regex=True)
    distances = values.where(values.notna(), buildings.map(BUILDING_DISTANCES))
    missing = distances.isna() & buildings.ne("")
    if missing.any():
        st.warning(
            "Enter the missing building distances in the same units as the original inventory."
        )
        for code in sorted(buildings[missing].unique()):
            value = st.number_input(
                f"{code} — Distance from Omni",
                min_value=0.0,
                step=1.0,
                value=None,
                key=f"distance-{digest}-{code}",
            )
            if value is not None:
                distances.loc[missing & buildings.eq(code)] = value
        if distances[missing].isna().any():
            st.stop()
    rooms[DIST] = distances
    return rooms


def checkbox(value):
    """Preserve blanks for the scheduler's missing-availability warnings."""
    if pd.isna(value):
        return None
    token = str(value).strip().casefold()
    if token in ("true", "1", "1.0", "yes", "y", "available", "checked", "✓", "✔", "☑"):
        return True
    if token in ("false", "0", "0.0", "no", "n", "unavailable", "unchecked", "✗", "☐", ""):
        return False
    raise InputError(
        f"Unrecognized availability value {value!r}. Use checked/unchecked or TRUE/FALSE."
    )


# 1. Upload and select worksheets
st.set_page_config(page_title="YMUN Room Scheduler", page_icon="📋", layout="wide")
st.title("YMUN Room Scheduler")
st.write(
    "Upload your rooming workbook, choose available rooms, and generate committee assignments."
)
uploads = st.file_uploader(
    "Upload rooming workbook(s)",
    type=["xlsx"],
    accept_multiple_files=True,
    help="Upload one combined workbook or separate committee, room, and availability workbooks.",
)

if not uploads:
    st.info("Upload one or more Excel workbooks to get started.")
    with st.expander("Required data · column names can vary"):
        st.markdown(
            "**Committees:** Committee, Number of delegates, Organ, Thursday, Friday, Saturday, Sunday. "
            "Day columns can be blank or omitted.\n\n"
            "**Rooms Available:** Room, Capacity and daily checkboxes. Checked means available. Distances are optional. "
            "Single-day flags and separate availability sheets are also supported."
        )
    st.stop()

books = []
file_hashes = []

try:
    for uploaded in uploads:
        data = uploaded.getvalue()
        books.append(load_workbook(data))
        file_hashes.append((uploaded.name, hashlib.sha256(data).hexdigest()))
except Exception as e:
    st.error(f"Cannot open {uploaded.name}: {e}")
    st.stop()

digest = hashlib.sha256(repr(file_hashes).encode()).hexdigest()

sheet_options = [(i, sheet) for i, book in enumerate(books) for sheet in book.sheet_names]


def sheet_label(option):
    i, sheet = option
    return f"{i + 1}. {uploads[i].name} / {sheet}"


def default_sheet(*names, fallback=0):
    for name in names:
        for j, (_, sheet) in enumerate(sheet_options):
            if sheet.casefold() == name.casefold():
                return j
    return fallback


st.subheader("Workbook setup")
a, b = st.columns(2)

committee_sheet = a.selectbox(
    "Committee sheet",
    sheet_options,
    index=default_sheet(
        "Committee List", "Schedule", "Committee Tester", "Committees", "Committee Information"
    ),
    format_func=sheet_label,
    key=f"c-{digest}",
)

room_fallback = next(
    (j for j, option in enumerate(sheet_options) if option[0] != committee_sheet[0]),
    0,
)
room_sheet = b.selectbox(
    "Room inventory sheet",
    sheet_options,
    index=default_sheet(
        "Rooms Available",
        "Room Availability",
        "Room Tester",
        "Room Inventory",
        "Rooms",
        "Room List",
        "Room Information",
        fallback=room_fallback,
    ),
    format_func=sheet_label,
    key=f"r-{digest}",
)


def read_selected(option):
    i, sheet = option
    return pd.read_excel(books[i], sheet_name=sheet)


# 2. Automatic header recognition and manual mapping
aliases = {
    "Committee": [
        "committee name",
        "committees",
        "committee title",
        "committee abbreviation",
        "committee id",
        "comm",
    ],
    "Number of delegates": [
        "delegates",
        "delegate count",
        "num delegates",
        "no of delegates",
        "total delegates",
        "number delegates",
        "committee size",
        "dels",
        "num dels",
        "size",
        "headcount",
        "registered delegates",
        "delegate size",
        "delegates tentative",
    ],
    "Organ": [
        "organ type",
        "committee type",
        "committee organ",
        "body",
        "category",
        "committee category",
        "division",
    ],
    "Room": ["room name", "room number", "room id", "rooms", "classroom", "room no", "location"],
    "Capacity": [
        "room capacity",
        "max capacity",
        "seating capacity",
        "seats",
        "max delegates",
        "cap",
        "maximum capacity",
    ],
    "Distance from Omni": [
        "distance",
        "distance to omni",
        "omni distance",
        "walk time",
        "minutes from omni",
        "walking distance",
    ],
    "Useable?": ["usable", "available", "availability", "is available", "is usable", "can use"],
    "Thursday": ["thu", "thur", "thurs"],
    "Friday": ["fri"],
    "Saturday": ["sat"],
    "Sunday": ["sun"],
}
weekdays = [d.title() for d in DAYS]

for number, day in enumerate(weekdays, 1):
    aliases[day].append(f"day {number}")


def clean_header(value):
    return re.sub(r"[\W_]+", "", str(value).casefold())


def candidates(field, columns):
    names = [field, *aliases[field]]
    if field in weekdays:
        names += [
            n + ending
            for n in names
            for ending in (" room", " assignment", " available", " availability")
        ]
    keys = {clean_header(n) for n in names}
    return [
        i for i, col in enumerate(columns) if clean_header(re.sub(r"\.\d+$", "", str(col))) in keys
    ]


# Prefer a combined inventory when all four day headers are present.
combined = "Daily checkboxes in room inventory"
separate = "Separate daily availability sheet"
snapshot = "Single-day availability"
headers = pd.read_excel(books[room_sheet[0]], sheet_name=room_sheet[1], nrows=0).columns
daily_index = default_sheet(
    "Daily Availability", "Availability", "Rooms", fallback=sheet_options.index(room_sheet)
)
default_mode = 0
if not all(candidates(day, headers) for day in weekdays):
    if sheet_options[daily_index] != room_sheet:
        default_mode = 1
    elif candidates("Useable?", headers):
        default_mode = 2
mode = st.radio(
    "Room availability format",
    [combined, separate, snapshot],
    index=default_mode,
    key=f"format-{digest}-{room_sheet}",
    horizontal=True,
)
daily = None
availability_sheet = None
if mode == separate:
    availability_sheet = st.selectbox(
        "Daily availability sheet",
        sheet_options,
        index=daily_index,
        format_func=sheet_label,
        key=f"daily-{digest}-{room_sheet}",
    )
elif mode == combined:
    availability_sheet = room_sheet
if mode != snapshot:
    st.caption(
        "Checked means available. Blank or unchecked means unavailable. Daily flags replace single-day flags."
    )

mapping_state = []
mapping_errors = []


def match_sheet(role, option, required, optional=()):
    frame = read_selected(option)
    fields = [*required, *optional]
    headers = list(frame.columns)
    matches = {field: candidates(field, headers) for field in fields}
    review = any(len(matches[f]) != 1 for f in required) or any(
        len(matches[f]) > 1 for f in optional
    )
    chosen = {}
    with st.expander(f"{role} · Match columns", expanded=review):
        if "Thursday" in optional:
            st.caption("Match any existing room assignments. An omitted day is treated as empty.")
        boxes = st.columns(2)
        for i, field in enumerate(fields):
            hits = matches[field]
            allow_skip = field in optional
            skip = "Use building lookup" if field == DIST else "No existing assignments"
            labels = ["Choose a column"] + ([skip] if allow_skip else [])
            labels += [f"{j+1} · {h}" for j, h in enumerate(headers)]
            offset = len(labels) - len(headers)
            default = hits[0] + offset if len(hits) == 1 else int(allow_skip and not hits)
            pick = boxes[i % 2].selectbox(
                field, labels, index=default, key=f"map-{digest}-{role}-{option}-{field}"
            )
            index = labels.index(pick)
            if index == 0:
                mapping_errors.append(f"{role} — choose a column for {field}.")
            elif index >= offset:
                source = index - offset
                if source in chosen:
                    mapping_errors.append(f"{role} — {headers[source]} is selected twice.")
                chosen[source] = field
            mapping_state.append((role, field, index))
    # Preserve unrelated columns without letting them override a manual choice.
    used = {f.lower().replace(" ", "_") for f in fields}
    output = []
    for i, header in enumerate(headers):
        if i in chosen:
            output.append(chosen[i])
            continue
        label = str(header).strip()
        while label.lower().replace(" ", "_") in used:
            label = "Source " + label
        used.add(label.lower().replace(" ", "_"))
        output.append(label)
    frame.columns = output
    return frame


st.subheader("Column mapping")
st.caption(
    "Check the suggested columns below. For unfamiliar headers, choose the matching column from each list."
)
try:
    raw = match_sheet(
        "Committees", committee_sheet, ["Committee", "Number of delegates", "Organ"], weekdays
    )
    room_fields = ["Room", "Capacity"]
    if mode == combined:
        room_fields.extend(weekdays)
    elif mode == snapshot:
        room_fields.append("Useable?")
    rooms = match_sheet("Room inventory", room_sheet, room_fields, [DIST])
    if mode == separate:
        daily = match_sheet("Daily availability", availability_sheet, ["Room", *weekdays])
    if mapping_errors:
        st.warning("\n\n".join(mapping_errors))
        st.stop()

    # 3. Translate spreadsheet values into the existing scheduler schema.
    committees = prepare_committees(raw)
    rooms = assign_distances(rooms.dropna(how="all").reset_index(drop=True))
    if mode == combined:
        daily = rooms[["Room", *weekdays]].copy()
    if daily is not None:
        for day in weekdays:
            daily[day] = daily[day].map(checkbox)
            if mode == combined:
                rooms[day] = daily[day]
    else:
        rooms["Useable?"] = rooms["Useable?"].map(checkbox)
    pools, warnings = room_pools(
        rooms,
        "daily" if daily is not None else "snapshot",
        daily,
    )
except (InputError, ValueError, KeyError) as e:
    st.error(str(e))
    st.stop()

# 4. Preserve prior assignments and preview the selected days.
st.divider()
st.subheader("Scheduling setup")
available = empty_days(committees)
if not available:
    st.success(
        "No completely empty day columns remain. Existing assignments will not be overwritten."
    )
    st.stop()
choices = [d.title() for d in available]
if daily is not None and len(available) > 1:
    choices.append("All empty days")
selection = st.selectbox("Day to schedule", choices)
days = available if selection == "All empty days" else [selection.lower()]
for day in days:
    previous = DAYS[: DAYS.index(day)]
    for prior in previous:
        if prior not in days and committees[prior].isna().any():
            warnings.append(
                f"{prior.title()} has missing history; {day.title()} rotation may be incomplete."
            )
warnings = list(dict.fromkeys(warnings))
for w in warnings:
    st.warning(w)
m1, m2, m3 = st.columns(3)
m1.metric("Committees", len(committees))
m2.metric(
    "Available rooms" if len(days) == 1 else "Available rooms (minimum)",
    min(len(pools[d]) for d in days),
)
m3.metric("Days to schedule", len(days))
with st.expander("Preview inputs"):
    ct, rt = st.tabs(["Committees", "Available rooms"])
    ct.dataframe(committees, hide_index=True, use_container_width=True)
    for d in days:
        rt.write(f"Available rooms — {d.title()}")
        rt.dataframe(pools[d], hide_index=True, use_container_width=True)
with st.expander("Scheduling rules"):
    building, rotation, preferences = st.tabs(
        ["Building requirements", "Room rotation", "Room preferences"]
    )
    building.caption(
        "Building requirements are hard constraints. Match room names by case-sensitive substring, as in the original R script. Row order sets organ priority."
    )
    config = building.data_editor(
        pd.DataFrame({"Organ": ["Specialized", "Crisis"], "Required building": ["LC", "WLH"]}),
        num_rows="dynamic",
        hide_index=True,
        use_container_width=True,
        key="organ_rules",
    )
    avoid_repeats = rotation.checkbox("Avoid previously assigned rooms", True)
    rotate = rotation.checkbox(
        "Prioritize committees previously in the Omni; avoid consecutive Omni days", True
    )
    fallback = rotation.checkbox(
        "Allow consecutive Omni only as a last resort", True, disabled=not rotate
    )
    avoid_lc = preferences.checkbox("Avoid LC for other committees when possible", True)
    avoid_wts = preferences.checkbox("Avoid WTS for other committees when possible", True)
    st.caption(
        "Capacity and one committee per room per day are always required. The default settings reproduce the original greedy priority and fallback order."
    )
rules_map = {}
for _, row in config.iterrows():
    if row.isna().all():
        continue
    if row.isna().any() or not str(row.iloc[0]).strip() or not str(row.iloc[1]).strip():
        st.error("Each building rule needs an organ and a room-name substring.")
        st.stop()
    organ, building = str(row.iloc[0]).strip(), str(row.iloc[1]).strip()
    if organ in rules_map:
        st.error(f"Duplicate building rule for {organ}")
        st.stop()
    rules_map[organ] = building
rules = Rules(rules_map, avoid_repeats, rotate, fallback, avoid_lc, avoid_wts)
# 5. Discard stale results after any input, distance or rule change.
signature = (
    digest,
    tuple(rooms[DIST]),
    tuple(mapping_state),
    committee_sheet,
    room_sheet,
    availability_sheet,
    mode,
    tuple(days),
    tuple(rules_map.items()),
    avoid_repeats,
    rotate,
    fallback,
    avoid_lc,
    avoid_wts,
)
if st.button("Generate room assignments", type="primary", use_container_width=True):
    try:
        with st.spinner("Assigning rooms..."):
            result, audit = schedule(committees, pools, days, rules)
            validate_generated(result, audit, pools, rules)
            output = export_workbook(result, audit, warnings, rooms=rooms, daily=daily)
        st.session_state["result"] = (signature, result, audit, output)
    except (InputError, ValueError, AssertionError) as e:
        st.session_state.pop("result", None)
        st.error(f"Scheduling failed: {e}")
if st.session_state.get("result") and st.session_state["result"][0] == signature:
    _, result, audit, output = st.session_state["result"]
    st.subheader("Results")
    count = audit.status.value_counts()
    assigned = int(count.get("Assigned", 0))
    relaxed = int(count.get("Fallback", 0))
    unassigned = int(count.get("Unassigned", 0))
    a, b, c = st.columns(3)
    a.metric("Assigned", assigned + relaxed)
    b.metric("With fallback", relaxed)
    c.metric("Unassigned", unassigned)
    if unassigned:
        st.warning(
            "Some committees could not be assigned. Review the assignment report before using these results. The greedy algorithm does not prove infeasibility."
        )
    else:
        st.success(
            "All selected committee-day assignments have rooms; generated assignments passed capacity, availability and uniqueness checks."
        )
    schedule_tab, report_tab, issues_tab = st.tabs(
        ["Final schedule", "Assignment report", "Issues and fallbacks"]
    )
    schedule_tab.dataframe(result, hide_index=True, use_container_width=True)
    report_tab.dataframe(audit, hide_index=True, use_container_width=True)
    issues = audit[audit.status.ne("Assigned")]
    if issues.empty:
        issues_tab.success("No fallbacks or unassigned committees.")
    else:
        issues_tab.dataframe(issues, hide_index=True, use_container_width=True)
    st.download_button(
        "Download Excel schedule",
        output,
        file_name="YMUN_Room_Assignments.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )
