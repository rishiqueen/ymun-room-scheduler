import os
import unittest
from io import BytesIO
import pandas as pd
from scheduler import Rules, InputError, prepare_committees, room_pools, schedule, validate_generated
from workbook import export_workbook

def committees(rows):
    return pd.DataFrame(rows,columns=["Committee","Number of delegates","Organ","Thursday","Friday"])

def rooms(rows):
    return pd.DataFrame(rows,columns=["Room","Capacity","Distance from Omni","Useable?"])

class SchedulerTests(unittest.TestCase):
    def run_day(self,c,r,rules=None,day="thursday"):
        rules=rules or Rules()
        p,_=room_pools(r)
        out,audit=schedule(c,p,[day],rules)
        validate_generated(out,audit,p,rules)
        return out.set_index("committee"),audit

    def test_reserved_buildings_and_capacity(self):
        c=committees([("Small",15,"Specialized",None,None),("Big",25,"Specialized",None,None),("Crisis",20,"Crisis",None,None),("GA",40,"GA",None,None)])
        r=rooms([("LC 2",25,4,True),("LC 1",15,2,True),("WLH 1",20,3,True),("PH 1",40,2,True),("Omni 1",50,0,False)])
        out,a=self.run_day(c,r)
        self.assertEqual(out.thursday.to_dict(),{"Small":"LC 1","Big":"LC 2","Crisis":"WLH 1","GA":"PH 1"})
        self.assertTrue(a.status.eq("Assigned").all())

    def test_omni_rotation(self):
        c=committees([("Prior Omni",30,"GA","Omni A",None),("Other",40,"GA","PH 2",None)])
        r=rooms([("Omni A",60,0,True),("PH 1",60,1,True)])
        out,_=self.run_day(c,r,day="friday")
        self.assertEqual(out.at["Prior Omni","friday"],"PH 1")
        self.assertEqual(out.at["Other","friday"],"Omni A")
        self.assertEqual(out.at["Prior Omni","thursday"],"Omni A")

    def test_preference_fallback_order(self):
        c=committees([("GA",20,"GA","PH 1",None)])
        r=rooms([("LC 1",30,1,True),("WTS 1",30,0,True),("PH 1",30,4,True)])
        out,a=self.run_day(c,r,day="friday")
        self.assertEqual(out.at["GA","friday"],"PH 1")
        self.assertEqual(a.iloc[0].reason,"Repeated room")

    def test_omni_fallback_optional(self):
        c=committees([("GA",20,"GA","Omni A",None)])
        r=rooms([("Omni B",30,0,True)])
        out,a=self.run_day(c,r,day="friday")
        self.assertEqual(out.at["GA","friday"],"Omni B")
        self.assertIn("Consecutive Omni",a.iloc[0].reason)
        out,a=self.run_day(c,r,Rules(allow_consecutive_omni_fallback=False),day="friday")
        self.assertIsNone(out.at["GA","friday"])
        self.assertEqual(a.iloc[0].status,"Unassigned")

    def test_no_double_booking_and_unassigned(self):
        c=committees([("A",20,"GA",None,None),("B",20,"GA",None,None)])
        r=rooms([("PH 1",20,0,True),("PH 2",19,0,True)])
        _,a=self.run_day(c,r)
        self.assertEqual(a.status.tolist(),["Assigned","Unassigned"])

    def test_daily_availability_replaces_snapshot(self):
        c=committees([("A",20,"GA",None,None)])
        r=rooms([("PH 1",25,0,False),("PH 2",25,1,True)])
        d=pd.DataFrame({"Room":["PH 1","PH 2"],"Thursday":[1,None],"Friday":[0,1],"Saturday":[0,0],"Sunday":[0,0]})
        p,w=room_pools(r,"daily",d)
        self.assertTrue(w)
        out,a=schedule(c,p,["thursday","friday"])
        validate_generated(out,a,p,Rules())
        self.assertEqual(out.iloc[0].thursday,"PH 1")
        self.assertEqual(out.iloc[0].friday,"PH 2")

    def test_custom_building_mapping(self):
        c=committees([("A",20,"GA",None,None)])
        r=rooms([("PH 1",25,0,True),("LC 1",25,1,True)])
        out,_=self.run_day(c,r,Rules(organ_buildings={"GA":"LC"}))
        self.assertEqual(out.at["A","thursday"],"LC 1")

    def test_reject_overwrite_and_invalid_data(self):
        c=committees([("A",20,"GA","PH 1",None)])
        r=rooms([("PH 1",25,0,True)])
        p,_=room_pools(r)
        with self.assertRaises(InputError): schedule(c,p,["thursday"])
        with self.assertRaises(InputError): prepare_committees(pd.concat([c,c]))
        r["Useable?"]=r["Useable?"].astype(object)
        r.loc[0,"Useable?"]="maybe"
        with self.assertRaises(InputError): room_pools(r)

    def test_export_roundtrip_and_literal_text(self):
        c=committees([("=1+1",20,"GA",None,None)])
        r=rooms([("PH 1",25,0,True)])
        p,_=room_pools(r)
        out,a=schedule(c,p,["thursday"])
        result=pd.read_excel(BytesIO(export_workbook(out,a)),sheet_name="Schedule")
        self.assertEqual(result.iloc[0].Committee,"=1+1")
        self.assertEqual(result.iloc[0].Thursday,"PH 1")

    @unittest.skipUnless(os.getenv("YMUN_TEST_WORKBOOK"), "Set YMUN_TEST_WORKBOOK to run private workbook integration test")
    def test_original_workbook(self):
        path=os.environ["YMUN_TEST_WORKBOOK"]
        c=prepare_committees(pd.read_excel(path,sheet_name="Committee Tester"))
        r=pd.read_excel(path,sheet_name="Room Tester")
        d=pd.read_excel(path,sheet_name="Rooms")
        for mode,days,source in [("snapshot",["saturday"],None),("daily",["saturday","sunday"],d)]:
            p,w=room_pools(r,mode,source)
            out,a=schedule(c,p,days)
            validate_generated(out,a,p,Rules())
            self.assertEqual(len(a),49*len(days))
            self.assertFalse(a.status.eq("Unassigned").any())
            pd.testing.assert_frame_equal(out.set_index("committee")[["thursday","friday"]],c.set_index("committee").sort_index()[["thursday","friday"]])
            export=export_workbook(out,a,w,rooms=r,daily=source)
            self.assertEqual(len(pd.read_excel(BytesIO(export),sheet_name="Schedule")),49)
            self.assertEqual(len(pd.read_excel(BytesIO(export),sheet_name="Room Tester")),92)

if __name__=="__main__":
    unittest.main()
