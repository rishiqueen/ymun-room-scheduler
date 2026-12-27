import hashlib
import pandas as pd
import streamlit as st
from scheduler import DAYS, Rules, InputError, prepare_committees, room_pools, empty_days, schedule, validate_generated
from workbook import load_workbook, export_workbook

st.set_page_config(page_title="YMUN Room Scheduler", page_icon="📋", layout="wide")
st.title("YMUN Room Scheduler")
st.write("Upload your rooming workbook, choose available rooms, and generate committee assignments.")
uploaded = st.file_uploader("Rooming workbook (.xlsx)", type=["xlsx"], help="Use the Committee Tester and Room Tester layout. Optional Rooms sheet provides daily availability.")
if not uploaded:
    st.info("Upload a workbook to get started.")
    with st.expander("Required spreadsheet columns"):
        st.markdown("**Committees:** Committee, Number of delegates, Organ, Thursday, Friday, Saturday, Sunday. Day columns can be blank or omitted.\n\n**Rooms:** Room, Capacity, Distance from Omni, Useable? (TRUE/FALSE). For daily availability, add Thursday–Sunday flags (1/0) in the room sheet or a separate Room + weekday sheet.")
    st.stop()
data = uploaded.getvalue()
digest = hashlib.sha256(data).hexdigest()
try:
    book = load_workbook(data)
except Exception as e:
    st.error(f"Cannot open workbook: {e}")
    st.stop()
sheets = book.sheet_names
def default(name): return sheets.index(name) if name in sheets else 0
st.subheader("Workbook setup")
a,b = st.columns(2)
committee_sheet = a.selectbox("Committee sheet", sheets, index=default("Committee Tester"), key=f"c-{digest}")
room_sheet = b.selectbox("Room inventory sheet", sheets,index=default("Room Tester"),key=f"r-{digest}")
mode = st.radio("Room availability", ["Single-day Useable? flag","Day-specific availability (Thursday–Sunday)"],horizontal=True)
daily = None
availability_sheet = None
if mode.startswith("Day-specific"):
    availability_sheet = st.selectbox("Sheet containing daily availability",sheets,index=default("Rooms") if "Rooms" in sheets else sheets.index(room_sheet))
try:
    if availability_sheet is not None:
        daily = pd.read_excel(book, sheet_name=availability_sheet)
        st.caption("Daily flags replace Useable? rather than combining with it. Check that administrative reservations are excluded before generating.")
    committees = prepare_committees(pd.read_excel(book,sheet_name=committee_sheet))
    rooms = pd.read_excel(book,sheet_name=room_sheet)
    pools, warnings = room_pools(rooms,"daily" if daily is not None else "snapshot",daily)
except (InputError, ValueError, KeyError) as e:
    st.error(str(e)); st.stop()
available = empty_days(committees)
if not available:
    st.success("No completely empty day columns remain. Existing assignments will not be overwritten.")
    st.stop()
choices = [d.title() for d in available]
if daily is not None and len(available)>1: choices.append("All empty days")
selection = st.selectbox("Day to schedule",choices)
days = available if selection=="All empty days" else [selection.lower()]
for day in days:
    previous = DAYS[:DAYS.index(day)]
    for prior in previous:
        if prior not in days and committees[prior].isna().any():
            warnings.append(f"{prior.title()} has missing history; {day.title()} rotation may be incomplete.")
warnings = list(dict.fromkeys(warnings))
for w in warnings: st.warning(w)
m1,m2,m3=st.columns(3)
m1.metric("Committees",len(committees))
m2.metric("Available rooms" if len(days)==1 else "Available rooms (minimum)",min(len(pools[d]) for d in days))
m3.metric("Days to schedule",len(days))
with st.expander("Preview inputs"):
    st.dataframe(committees,hide_index=True,use_container_width=True)
    for d in days:
        st.write(f"Available rooms — {d.title()}")
        st.dataframe(pools[d],hide_index=True,use_container_width=True)
with st.expander("Scheduling rules"):
    st.caption("Building requirements are hard constraints. Match room names by case-sensitive substring, as in the original R script. Row order sets organ priority.")
    config = st.data_editor(pd.DataFrame({"Organ":["Specialized","Crisis"],"Required building":["LC","WLH"]}),num_rows="dynamic",hide_index=True,use_container_width=True,key="organ_rules")
    avoid_repeats=st.checkbox("Avoid previously assigned rooms",True)
    rotate=st.checkbox("Prioritize committees previously in the Omni; avoid consecutive Omni days",True)
    fallback=st.checkbox("Allow consecutive Omni only as a last resort",True,disabled=not rotate)
    avoid_lc=st.checkbox("Avoid LC for other committees when possible",True)
    avoid_wts=st.checkbox("Avoid WTS for other committees when possible",True)
    st.caption("Capacity and one committee per room per day are always required. The default settings reproduce the original greedy priority and fallback order.")
rules_map={}
for _, row in config.iterrows():
    if row.isna().all(): continue
    if row.isna().any() or not str(row.iloc[0]).strip() or not str(row.iloc[1]).strip():
        st.error("Each building rule needs an organ and a room-name substring."); st.stop()
    organ,building=str(row.iloc[0]).strip(),str(row.iloc[1]).strip()
    if organ in rules_map:
        st.error(f"Duplicate building rule for {organ}"); st.stop()
    rules_map[organ]=building
rules=Rules(rules_map,avoid_repeats,rotate,fallback,avoid_lc,avoid_wts)
signature=(digest,committee_sheet,room_sheet,availability_sheet,mode,tuple(days),tuple(rules_map.items()),avoid_repeats,rotate,fallback,avoid_lc,avoid_wts)
if st.button("Generate room assignments",type="primary",use_container_width=True):
    try:
        with st.spinner("Assigning rooms..."):
            result,audit=schedule(committees,pools,days,rules)
            validate_generated(result,audit,pools,rules)
            output=export_workbook(result,audit,warnings,rooms=rooms,daily=daily)
        st.session_state["result"]=(signature,result,audit,output)
    except (InputError,ValueError,AssertionError) as e:
        st.session_state.pop("result",None)
        st.error(f"Scheduling failed: {e}")
if st.session_state.get("result") and st.session_state["result"][0]==signature:
    _,result,audit,output=st.session_state["result"]
    st.subheader("Results")
    count=audit.status.value_counts()
    assigned=int(count.get("Assigned",0)); relaxed=int(count.get("Fallback",0)); unassigned=int(count.get("Unassigned",0))
    a,b,c=st.columns(3)
    a.metric("Assigned",assigned+relaxed); b.metric("With fallback",relaxed); c.metric("Unassigned",unassigned)
    if unassigned: st.warning("Some committees could not be assigned. Review the assignment report before using these results. The greedy algorithm does not prove infeasibility.")
    else: st.success("All selected committee-day assignments have rooms; generated assignments passed capacity, availability and uniqueness checks.")
    schedule_tab,report_tab=st.tabs(["Schedule","Assignment report"])
    with schedule_tab:
        st.dataframe(result,hide_index=True,use_container_width=True)
    with report_tab:
        only_issues=st.checkbox("Show only fallbacks and unassigned")
        st.dataframe(audit[audit.status.ne("Assigned")] if only_issues else audit,hide_index=True,use_container_width=True)
    st.download_button("Download Excel schedule",output,file_name="YMUN_Room_Assignments.xlsx",mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",type="primary")
