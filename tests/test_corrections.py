from tests.support import CabinetCase, require_ok, simultaneous


class CorrectionKioskTests(CabinetCase):
    def open_pair(self, right_width=4):
        self.site.install(("L", 4), ("R", right_width))
        a = self.site.issue("a", 4, work_id="A")
        b = self.site.issue("b", right_width, work_id="B")
        da, db = self.site.deposit(a), self.site.deposit(b)
        request = {
            "request_id": "check-labels",
            "items": [
                {"credential": a["credential"], "deposit_id": da["deposit_id"], "observed_work_id": "B"},
                {"credential": b["credential"], "deposit_id": db["deposit_id"], "observed_work_id": "A"},
            ],
        }
        return a, b, da, db, request

    def test_replay_returns_same_receipt_across_restart(self):
        a, b, da, db, request = self.open_pair()
        first = require_ok(self.site.kiosk.post("/corrections", request))
        self.site.kiosk.restart()
        second = require_ok(self.site.kiosk.post("/corrections", request))
        self.assertEqual(second, first)

    def test_offline_correction_accepted_with_desk_stopped(self):
        a, b, da, db, request = self.open_pair()
        self.site.desk.stop()
        correction = require_ok(self.site.kiosk.post("/corrections", request))
        self.assertTrue(correction["correction_receipt"])
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        self.site.desk.start()
        self.assertEqual(pa["slot_id"], "R")
        self.assertEqual(pa["grant_id"], a["grant_id"])
        self.assertEqual(pa["correction_id"], correction["correction_id"])

    def test_invalid_shapes_are_422(self):
        self.open_pair()
        for body in (
            {"request_id": "x"},
            {"request_id": "x", "items": []},
            {"request_id": "x", "items": [{"credential": "c"}]},
            {"request_id": "  ", "items": []},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.site.kiosk.post("/corrections", body)[0], 422)

    def test_wrong_deposit_id_rejected(self):
        a, b, da, db, request = self.open_pair()
        request["items"][0]["deposit_id"] = "unknown-deposit"
        self.assertEqual(self.site.kiosk.post("/corrections", request)[0], 409)

    def test_labels_not_swapped_rejected(self):
        a, b, da, db, request = self.open_pair()
        request["items"][0]["observed_work_id"] = "A"
        self.assertEqual(self.site.kiosk.post("/corrections", request)[0], 409)

    def test_same_work_cannot_correct(self):
        self.site.install(("L", 4), ("R", 4))
        a = self.site.issue("a", 4, work_id="A")
        b = self.site.issue("b", 4, work_id="A")
        da, db = self.site.deposit(a), self.site.deposit(b)
        request = {
            "request_id": "same-work",
            "items": [
                {"credential": a["credential"], "deposit_id": da["deposit_id"], "observed_work_id": "A"},
                {"credential": b["credential"], "deposit_id": db["deposit_id"], "observed_work_id": "A"},
            ],
        }
        self.assertEqual(self.site.kiosk.post("/corrections", request)[0], 409)

    def test_deposit_replay_after_correction_unchanged(self):
        a, b, da, db, request = self.open_pair()
        require_ok(self.site.kiosk.post("/corrections", request))
        self.assertEqual(self.site.deposit(a), da)
        self.assertEqual(self.site.deposit(b), db)

    def test_second_correction_of_same_deposits_rejected(self):
        a, b, da, db, request = self.open_pair()
        require_ok(self.site.kiosk.post("/corrections", request))
        changed = {**request, "request_id": "another"}
        self.assertEqual(self.site.kiosk.post("/corrections", changed)[0], 409)

    def test_correction_and_first_pickup_arbitrated_by_submission(self):
        a, b, da, db, request = self.open_pair()
        correction_action = lambda: self.site.kiosk.post("/corrections", request)
        pickup_action = lambda: self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]})
        correction_result, pickup_result = simultaneous(correction_action, pickup_action)

        if correction_result[0] == 409:
            # First pickup committed first: it used the original slot and the
            # correction can never be lodged for these deposits afterwards.
            self.assertEqual(pickup_result[1]["slot_id"], "L")
            self.assertEqual(self.site.kiosk.post("/corrections", request)[0], 409)
        else:
            # Correction committed first: the pickup is a corrected first receipt.
            self.assertEqual(correction_result[0], 200)
            self.assertEqual(pickup_result[0], 200)
            self.assertEqual(pickup_result[1]["slot_id"], "R")
            self.assertEqual(pickup_result[1]["correction_id"], correction_result[1]["correction_id"])
            self.assertEqual(
                require_ok(self.site.kiosk.post("/corrections", request)), correction_result[1],
            )
            self.assertEqual(
                self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]})[1],
                pickup_result[1],
            )


class CorrectionReconcileTests(CabinetCase):
    def open_corrected(self):
        self.site.install(("L", 4), ("R", 4))
        a = self.site.issue("a", 4, work_id="A")
        b = self.site.issue("b", 4, work_id="B")
        da, db = self.site.deposit(a), self.site.deposit(b)
        request = {
            "request_id": "check-labels",
            "items": [
                {"credential": a["credential"], "deposit_id": da["deposit_id"], "observed_work_id": "B"},
                {"credential": b["credential"], "deposit_id": db["deposit_id"], "observed_work_id": "A"},
            ],
        }
        correction = require_ok(self.site.kiosk.post("/corrections", request))
        return a, b, da, db, correction

    def test_correction_only_reconcile(self):
        a, b, da, db, correction = self.open_corrected()
        report = {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": correction["correction_receipt"],
        }
        result = require_ok(self.site.desk.post("/reconcile", report))
        self.assertEqual(result, {
            "cabinet_id": self.site.cabinet_id,
            "correction_id": correction["correction_id"],
        })
        status = self.site.status(a)
        self.assertEqual(status["correction_id"], correction["correction_id"])
        self.assertEqual(status["actual_slot_id"], "R")
        self.assertEqual(status["slot_id"], "L")
        self.assertEqual(status["status"], "issued")
        self.assertIsNone(status["closure"])

    def test_invalid_correction_receipt_keeps_books(self):
        a, b, da, db, correction = self.open_corrected()
        report = {"cabinet_id": self.site.cabinet_id, "correction_receipt": "bogus.token"}
        self.assertEqual(self.site.desk.post("/reconcile", report)[0], 409)
        self.assertNotIn("correction_id", self.site.status(a))
        # Ordinary reconcile path is unaffected.
        self.assertEqual(
            self.site.reconcile(a, deposit=da)["status"], "pending",
        )

    def test_correction_first_then_pickup_closes_directly(self):
        a, b, da, db, correction = self.open_corrected()
        correction_report = {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": correction["correction_receipt"],
        }
        require_ok(self.site.desk.post("/reconcile", correction_report))
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        result = require_ok(self.site.desk.post("/reconcile", self.site.reconcile_body(a, pickup=pa)))
        self.assertEqual(result["status"], "closed")
        self.assertEqual(result["closure"], {
            "deposit_id": db["deposit_id"], "pickup_id": pa["pickup_id"],
        })

    def test_no_partial_effect_on_conflict(self):
        a, b, da, db, correction = self.open_corrected()
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        bad = {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": correction["correction_receipt"],
            "pickup_receipt": "invalid",
        }
        self.assertEqual(self.site.desk.post("/reconcile", bad)[0], 409)
        self.assertNotIn("correction_id", self.site.status(a))
        self.assertEqual(self.site.status(a)["status"], "issued")

    def test_late_correction_does_not_release_wrong_slot(self):
        a, b, da, db, correction = self.open_corrected()
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        held = self.site.desk.post("/reconcile", self.site.reconcile_body(a, pickup=pa))
        self.assertEqual(held[0], 202)
        require_ok(self.site.desk.post("/reconcile", {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": correction["correction_receipt"],
        }))
        c = require_ok(self.site.desk.post("/grants", self.site.grant_body("c", 4, work_id="C")))
        self.assertEqual(c["slot_id"], "R")
        dc = self.site.deposit(c)
        # Replaying the old correction receipt cannot touch the new commitment.
        require_ok(self.site.desk.post("/reconcile", {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": correction["correction_receipt"],
        }))
        self.assertEqual(self.site.pickup(dc)["slot_id"], "R")
        self.assertEqual(self.site.pickup(da), pa)

    def test_reconcile_requires_at_least_one_receipt(self):
        self.assertEqual(
            self.site.desk.post("/reconcile", {"cabinet_id": self.site.cabinet_id})[0], 422,
        )

    def test_correction_and_matching_pickup_in_one_submission(self):
        a, b, da, db, correction = self.open_corrected()
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        body = {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": correction["correction_receipt"],
            "pickup_receipt": pa["pickup_receipt"],
        }
        result = require_ok(self.site.desk.post("/reconcile", body))
        self.assertEqual(result["status"], "closed")
        self.assertEqual(result["closure"]["deposit_id"], db["deposit_id"])
        self.assertEqual(self.site.status(a)["actual_slot_id"], "R")

    def test_corrected_pickup_wrong_cabinet_rejected(self):
        a, b, da, db, correction = self.open_corrected()
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        body = {
            "cabinet_id": "annex",
            "pickup_receipt": pa["pickup_receipt"],
        }
        self.assertEqual(self.site.desk.post("/reconcile", body)[0], 409)
        self.assertEqual(self.site.status(a)["status"], "issued")

    def test_mismatched_correction_id_with_pickup_rejected(self):
        a, b, da, db, correction = self.open_corrected()
        pa = require_ok(self.site.kiosk.post("/pickups", {"pickup_ticket": da["pickup_ticket"]}))
        # First lodge the real correction, then submit the pickup under a forged
        # second correction id is impossible without the key; instead a plain
        # conflicting correction token string is rejected at evidence validation.
        body = {
            "cabinet_id": self.site.cabinet_id,
            "correction_receipt": "forged.evidence",
            "pickup_receipt": pa["pickup_receipt"],
        }
        self.assertEqual(self.site.desk.post("/reconcile", body)[0], 409)
        self.assertEqual(self.site.status(a)["status"], "issued")


if __name__ == "__main__":
    import unittest

    unittest.main(verbosity=2)
