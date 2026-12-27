import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402

NOW = datetime(2030, 1, 7, 8, 0)          # a Monday, before opening


class AppointmentTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.now = NOW
        self.app = create_app(os.path.join(self.dir.name, "t.db"), now=lambda: self.now)
        self.http = self.app.test_client()

    def tearDown(self):
        self.dir.cleanup()

    def book(self, **changes):
        body = dict(doctor_id=1, patient="Test Patient", phone="011 555 0100",
                    starts="2030-01-07T10:00", duration=30, reason="Check-up")
        return self.http.post("/api/appointments", json={**body, **changes})

    def test_book_and_list(self):
        self.assertEqual(self.book().status_code, 201)
        rows = self.http.get("/api/appointments?date=2030-01-07").json
        self.assertEqual([(r["patient"], r["ends"]) for r in rows],
                         [("Test Patient", "2030-01-07T10:30")])

    def test_overlap_is_refused_and_back_to_back_is_fine(self):
        self.book()
        for start in ("10:00", "10:15", "09:45"):
            self.assertEqual(self.book(starts=f"2030-01-07T{start}").status_code, 409, start)
        self.assertEqual(self.book(starts="2030-01-07T10:30").status_code, 201)
        self.assertEqual(self.book(starts="2030-01-07T09:30").status_code, 201)
        self.assertEqual(self.book(doctor_id=2, patient="Someone Else").status_code, 201)

    def test_patient_cannot_be_in_two_rooms_at_once(self):
        self.book()
        self.assertEqual(self.book(doctor_id=2, starts="2030-01-07T10:15").status_code, 409)
        self.assertEqual(self.book(doctor_id=2, starts="2030-01-07T10:30").status_code, 201)

    def test_future_appointment_cannot_be_completed(self):
        url = f"/api/appointments/{self.book().json['id']}/status"
        self.assertEqual(self.http.patch(url, json={"status": "completed"}).status_code, 409)
        self.now = datetime(2030, 1, 7, 10, 0)
        self.assertEqual(self.http.patch(url, json={"status": "completed"}).status_code, 200)

    def test_bad_input(self):
        cases = [dict(patient=" "), dict(patient=None), dict(phone="abc"), dict(doctor_id=99),
                 dict(doctor_id=None), dict(duration=20), dict(starts="tomorrow"),
                 dict(starts="2030-01-07T10:07"), dict(starts="2030-01-06T10:00"),
                 dict(starts="2030-01-07T08:45"), dict(starts="2030-01-07T16:45"),
                 dict(starts="2030-01-13T10:00"), dict(reason="x" * 301)]
        for case in cases:
            res = self.book(**case)
            self.assertEqual(res.status_code, 400, case)
            self.assertTrue(res.json["error"])
        self.assertEqual(self.http.post("/api/appointments", json=[1]).status_code, 400)
        self.assertEqual(self.http.post("/api/appointments", data="no").status_code, 400)

    def test_last_slot_of_the_day(self):
        self.assertEqual(self.book(starts="2030-01-07T16:30").status_code, 201)

    def test_reschedule(self):
        a, _ = self.book().json, self.book(starts="2030-01-07T11:00")
        url = f"/api/appointments/{a['id']}"
        move = {**a, "duration": 30}
        self.assertEqual(self.http.put(url, json={**move, "starts": "2030-01-07T10:15"}).status_code, 200)
        self.assertEqual(self.http.put(url, json={**move, "starts": "2030-01-07T11:15"}).status_code, 409)
        self.assertEqual(self.http.put("/api/appointments/999", json=move).status_code, 404)

    def test_cancel_frees_the_slot_and_undo_checks_it(self):
        a = self.book().json
        url = f"/api/appointments/{a['id']}/status"
        self.assertEqual(self.http.patch(url, json={"status": "cancelled"}).status_code, 200)
        self.assertEqual(self.book(patient="Second Patient").status_code, 201)
        self.assertEqual(self.http.patch(url, json={"status": "booked"}).status_code, 409)
        self.assertEqual(self.http.patch(url, json={"status": "lost"}).status_code, 400)
        self.assertEqual(self.http.patch(url, json=["booked"]).status_code, 400)
        self.assertEqual(self.http.put(f"/api/appointments/{a['id']}",
                                       json={**a, "duration": 30}).status_code, 409)

    def test_free_slots(self):
        self.book()
        url = "/api/slots?doctor_id=1&duration=30&date="
        free = self.http.get(url + "2030-01-07").json
        self.assertIn("09:30", free)
        self.assertIn("10:30", free)
        self.assertFalse({"09:45", "10:00", "10:15", "16:45"} & set(free))
        self.assertEqual(self.http.get(url + "2030-01-13").json, [])       # Sunday
        self.assertEqual(self.http.get(url + "2030-01-05").json, [])       # past
        self.assertEqual(self.http.get("/api/slots").status_code, 400)
        self.assertEqual(self.http.get("/api/slots?doctor_id=99&duration=30&date=2030-01-07").status_code, 400)

    def test_search_treats_symbols_as_text(self):
        self.book(patient="Ann O'Neil")
        self.assertEqual(len(self.http.get("/api/appointments?q=o'neil").json), 1)
        self.assertEqual(self.http.get("/api/appointments?q=%25").json, [])

    def test_two_people_booking_at_once(self):
        codes, gate = [], threading.Barrier(8)

        def attempt():
            client = self.app.test_client()
            gate.wait()
            codes.append(client.post("/api/appointments", json=dict(
                doctor_id=1, patient="Racer", phone="0115550100",
                starts="2030-01-07T14:00", duration=30)).status_code)

        threads = [threading.Thread(target=attempt) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(codes), [201] + [409] * 7)


if __name__ == "__main__":
    unittest.main()
