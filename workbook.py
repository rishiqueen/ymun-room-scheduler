"""Workbook input/output helpers; never modifies the uploaded source."""
from io import BytesIO
import pandas as pd
from scheduler import DAYS

def load_workbook(data):
    return pd.ExcelFile(BytesIO(data), engine="openpyxl")

def export_workbook(schedule, audit, warnings=(), rooms=None, daily=None):
    output = BytesIO()
    pretty = {"committee":"Committee","organ":"Organ","number_of_delegates":"Number of delegates", **{d:d.title() for d in DAYS}}
    cols = ["committee", "number_of_delegates", "organ", *DAYS]
    schedule = schedule[cols + [c for c in schedule.columns if c not in cols]].rename(columns=pretty)
    report = audit.rename(columns={c:c.title() for c in audit.columns})
    summary = audit.groupby(["day","status"], sort=False).size().unstack(fill_value=0).reindex(columns=["Assigned","Fallback","Unassigned"],fill_value=0).reset_index()
    summary.columns = ["Day","Assigned without fallback","Assigned with fallback","Unassigned"]
    with pd.ExcelWriter(output, engine="xlsxwriter", engine_kwargs={"options":{"strings_to_formulas":False,"strings_to_urls":False}}) as writer:
        frames = {"Schedule":schedule,"Assignment report":report,"Summary":summary}
        if rooms is not None: frames["Room Tester"] = rooms
        if daily is not None: frames["Rooms"] = daily
        if warnings: frames["Input warnings"] = pd.DataFrame({"Warning":list(warnings)})
        header = writer.book.add_format({"bold":True,"bg_color":"#233B50","font_color":"#FFFFFF","text_wrap":True})
        for name, frame in frames.items():
            frame.to_excel(writer,sheet_name=name,index=False)
            ws=writer.sheets[name]
            ws.freeze_panes(1, 1 if name=="Schedule" else 0)
            ws.autofilter(0,0,len(frame),len(frame.columns)-1)
            ws.set_row(0,30)
            for i,col in enumerate(frame.columns):
                ws.write(0,i,col,header)
                width=min(72,max(14,len(str(col))+2, max((len(str(v)) for v in frame[col].dropna()),default=0)+2))
                ws.set_column(i,i,width)
    return output.getvalue()
