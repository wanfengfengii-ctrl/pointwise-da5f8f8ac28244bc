import json
import unittest

from tests.support import CabinetCase, require_ok


class CorrectionScenario(CabinetCase):
    def open_pair(self, right_width=4):
        self.site.install(("L", 4), ("R", right_width))
        a = self.site.issue("a", 4, work_id="A")
        b = self.site.issue("b", right_width, work_id="B")
        self.assertEqual((a["slot_id"], b["slot_id"]), ("L", "R"))
        da, db = self.site.deposit(a), self.site.deposit(b)
        request = {
            "request_id": "check-labels",
            "items": [
                {"credential": a["credential"], "deposit_id": da["deposit_id"], "observed_work_id": "B"},
                {"credential": b["credential"], "deposit_id": db["deposit_id"], "observed_work_id": "A"},
            ],
        }
        return a, b, da, db, request

    def test_corrected_pickup_and_slot_reuse(self):
        a, b, da, db, request = self.open_pair()
        site = self.site
        site.desk.stop()
        held = site.kiosk.hold_response("/corrections", request)
        self.assertEqual(held.status, 200, held.observed_body)
        site.kiosk.restart()
        correction = require_ok(site.kiosk.post("/corrections", request))
        self.assertEqual(correction, held.observed_body)
        changed = {**request, "items": [{**request["items"][0], "observed_work_id": "A"}, request["items"][1]]}
        self.assertEqual(site.kiosk.post("/corrections", changed)[0], 409)
        self.assertEqual(site.kiosk.post("/corrections", {**request, "request_id": "second"})[0], 409)
        self.assertEqual(site.deposit(a), da)
        pa = site.pickup(da)
        self.assertEqual(
            (pa["grant_id"], pa["slot_id"], pa["deposit_id"], pa["correction_id"]),
            (a["grant_id"], "R", db["deposit_id"], correction["correction_id"]),
        )
        site.kiosk.restart()
        self.assertEqual(site.pickup(da), pa)

        site.desk.start()
        a_report = site.reconcile_body(a, pickup=pa)
        self.assertEqual(site.desk.post("/reconcile", a_report)[0], 202)
        c_request = site.grant_body("c", 4, work_id="C")
        self.assertEqual(site.desk.post("/grants", c_request)[0], 409)
        site.desk.restart()
        correction_report = {"cabinet_id": site.cabinet_id, "correction_receipt": correction["correction_receipt"]}
        self.assertEqual(site.desk.post("/reconcile", {**correction_report, "pickup_receipt": "invalid"})[0], 409)
        self.assertEqual(site.status(a)["status"], "pending")
        self.assertIsNone(site.status(a).get("correction_id"))
        require_ok(site.desk.post("/reconcile", correction_report))
        status = site.status(a)
        self.assertEqual((status["status"], status["slot_id"], status["actual_slot_id"]), ("closed", "L", "R"))
        self.assertEqual(status["correction_id"], correction["correction_id"])
        self.assertEqual(status["closure"]["deposit_id"], db["deposit_id"])
        self.assertEqual(status["closure"]["pickup_id"], pa["pickup_id"])
        self.assertNotEqual(site.status(b)["status"], "closed")
        c = require_ok(site.desk.post("/grants", c_request))
        self.assertEqual(c["slot_id"], "R")
        dc = site.deposit(c)

        site.reconcile(a, deposit=da)
        site.reconcile(b, deposit=db)
        require_ok(site.desk.post("/reconcile", a_report))
        require_ok(site.desk.post("/reconcile", correction_report))
        self.assertEqual(site.status(a)["closure"], status["closure"])
        self.assertEqual(site.status(a)["deposit_receipt"], da["deposit_receipt"])
        self.assertEqual(site.pickup(da), pa)

        pb = site.pickup(db)
        self.assertEqual(
            (pb["grant_id"], pb["slot_id"], pb["deposit_id"], pb["correction_id"]),
            (b["grant_id"], "L", da["deposit_id"], correction["correction_id"]),
        )
        self.assertEqual(site.reconcile(b, deposit=db, pickup=pb)["status"], "closed")
        self.assertEqual(site.issue("d", 4)["slot_id"], "L")
        self.assertEqual(site.desk.post("/grants", site.grant_body("extra", 4))[0], 409)
        self.assertEqual(site.pickup(dc)["grant_id"], c["grant_id"])
        print("POINTWISE_SCENARIO " + json.dumps({
            "a_original_slot": status["slot_id"], "a_actual_slot": pa["slot_id"],
            "b_actual_slot": pb["slot_id"], "c_slot_reused_after_a": c["slot_id"],
        }), flush=True)

    def test_pickup_wins_before_correction(self):
        a, _, da, db, request = self.open_pair()
        pa = self.site.pickup(da)
        self.assertEqual(pa["slot_id"], "L")
        self.assertEqual(self.site.kiosk.post("/corrections", request)[0], 409)
        self.assertEqual(self.site.pickup(da), pa)
        self.assertEqual(self.site.pickup(db)["slot_id"], "R")
        self.assertEqual(self.site.reconcile(a, deposit=da, pickup=pa)["status"], "closed")

    def test_actual_cabinet_slot_must_fit(self):
        _, _, da, db, request = self.open_pair(right_width=6)
        self.assertEqual(self.site.kiosk.post("/corrections", request)[0], 409)
        self.assertEqual(self.site.pickup(da)["slot_id"], "L")
        self.assertEqual(self.site.pickup(db)["slot_id"], "R")


if __name__ == "__main__":
    unittest.main(verbosity=2)
