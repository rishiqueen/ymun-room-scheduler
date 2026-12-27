# YMUN Room Scheduler

A Python / Streamlit application porting the original YMUN LIII R room-assignment algorithm. The scheduling engine is independent of the interface and can be tested without Streamlit.

## Organizer workflow

1. Upload the .xlsx workbook. Select the committee roster and room inventory sheets (defaults: Committee Tester and Room Tester).
2. Choose availability:
   - **Single-day snapshot:** Useable? is the availability for the selected day only. Update it before scheduling another day.
   - **Day-specific:** use Thursday–Sunday availability in the inventory or a separate sheet named Rooms. These flags replace the snapshot, and unavailable or unknown rooms are excluded. Verify the flags reflect administrative reservations before scheduling.
3. Select a completely empty day, or all completely empty days if using daily flags. Previously assigned days are not overwritten.
4. Review the default scheduling rules, or modify the required building mappings and preferences.
5. Generate, review any fallback/unassigned rows, and download the Excel workbook. It contains Schedule, Assignment report, Summary, and input warnings where applicable.

To schedule another day using a new snapshot, reopen the exported workbook (it includes the updated Schedule and Room Tester sheets) after updating the room inventory availability in Excel for that day. Daily mode also includes a Rooms sheet with the uploaded daily flags. The app does not alter your uploaded workbook or copy unrelated sheets into the export.

### Input columns

| Committee roster | Room inventory | Optional separate daily availability |
| --- | --- | --- |
| Committee | Room | Room |
| Number of delegates | Capacity | Thursday |
| Organ | Distance from Omni | Friday |
| Thursday | Useable? (snapshot only) | Saturday |
| Friday | Thursday–Sunday (daily mode if same sheet) | Sunday |
| Saturday | | |
| Sunday | | |

Day columns are optional in the roster; omitted days start blank. Availability accepts TRUE/FALSE, 1/0, yes/no. Missing flags mean unavailable. Distance must be nonnegative and is used for relative sorting. Room and committee identifiers must be unique. The real conference workbook's other Committees sheet is not in the required roster format; use the Committee Tester structure instead. Include only actual committees to be scheduled; block rooms reserved for admin, lounges, etc. in the availability data.

## Local development (Windows)

Install Python 3.11 or 3.12. Open PowerShell in the extracted repository folder:

    py -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
    .venv\Scripts\python -m streamlit run app.py

macOS/Linux:

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    .venv/bin/python -m streamlit run app.py

## Hosting on Streamlit Community Cloud

1. Create a GitHub repository, ideally owned by YMUN with at least two continuing maintainers. Do not upload real conference workbooks or confidential data.
2. Commit the source files, requirements, tests and hidden .streamlit configuration. The .gitignore excludes Excel files by default.
3. Sign in to https://share.streamlit.io/ with GitHub. Create an app, select the repository and branch, and use app.py as the entrypoint.
4. Select Python 3.11 or 3.12 if available; deploy. Share the generated app URL with organizers. Configure access appropriately if data is confidential.
5. Record the app URL and GitHub repository in the YMUN handoff materials. App hibernation and free-tier resource limits may apply. Review access, free-tier terms and dependencies each year. If free hosting changes, the same source can be deployed elsewhere or run locally.

The app processes uploads in memory, does not deliberately store them on disk or maintain a database, and exports a new file. On a hosted app, the workbook is sent to the hosting server for processing; check YMUN data-handling policy before using real data. A public app is not an access-control mechanism. No production deployment/account setup is included in this package.

## Rules

Hard rules: no duplicate room per generated day, capacity, availability, required organ-to-building mappings (default Specialized → LC, Crisis → WLH). Dedicated groups run in mapping order and smallest delegate count first, choosing the smallest fitting room. Other committees then run in order of most-recent Omni assignment, number of prior Omni assignments, then largest delegate count. Rooms rank by distance, then capacity.

Fallback sequence for other committees (defaults):

1. No WTS, no LC, no previously used room.
2. Allow repeat rooms.
3. Allow LC but prefer no repeated room, still no WTS.
4. Allow LC and repeats, still no WTS.
5. Allow WTS.
6. If the previous day was Omni and no other option fits, allow consecutive Omni.

Consecutive Omni avoidance applies to non-dedicated groups only, matching the original script. Building substrings are case-sensitive except Omni detection. Soft-rule checkboxes remove those restrictions when disabled. An unassigned result means the greedy algorithm found no room at that step, not proof of infeasibility. The engine does not backtrack or globally optimize multiple days. Previously filled days are kept as history and are not revalidated or repaired.

## Tests

    python -m unittest discover -s tests -v

Optional private integration test (do not commit the workbook):

    YMUN_TEST_WORKBOOK="/path/to/your/workbook.xlsx" python -m unittest discover -s tests -v

The supplied test workbook contains 49 committees, 92 rooms, Thursday and Friday assignments, and blank Saturday and Sunday. The Python engine was tested on the single-day Saturday snapshot and the separate daily availability sheet for Saturday and Sunday. It assigned all 49 Saturday committees with either mode, and all 49 Sunday committees in daily mode with one fallback. Generated assignments passed the independent capacity, availability, uniqueness, and configured hard-rule checks; prior schedule cells were unchanged.

The R runtime and Streamlit package were not available in the development environment; exact cross-runtime parity and browser/hosted interface testing remain to be done. The completed tentative schedule in the workbook has different Thursday/Friday assignments from the input tester, so it is not a valid direct equality baseline.

## Source layout

- scheduler.py: validation, deterministic scheduling and generated-assignment checks
- workbook.py: workbook I/O and export
- app.py: Streamlit interface
- tests/: unit and optional private-workbook integration tests

Original scheduling logic: YMUN LIII Room Assigner V1 (R), provided by the project author. No real conference data is included in this repository.
