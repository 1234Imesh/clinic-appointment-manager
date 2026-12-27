"""Clinic appointment manager: a small Flask API with a SQLite database.

Times are stored as local clinic time in the form YYYY-MM-DDTHH:MM.
"""
import os
import re
import sqlite3
from datetime import datetime, timedelta

from flask import Flask, g, jsonify, request

OPEN, CLOSE = "09:00", "17:00"          # clinic hours
DURATIONS = (15, 30, 45, 60)            # minutes
STATUSES = ("booked", "completed", "cancelled")
FMT = "%Y-%m-%dT%H:%M"

SCHEMA = """
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, specialty TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY,
    doctor_id INTEGER NOT NULL REFERENCES doctors(id),
    patient TEXT NOT NULL, phone TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
    starts TEXT NOT NULL, ends TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'completed', 'cancelled')));
CREATE INDEX IF NOT EXISTS idx_appt ON appointments (doctor_id, starts);
"""
DOCTORS = [("Dr Amaya Perera", "General practice"),
           ("Dr Tom Hollis", "Cardiology"),
           ("Dr Nisha Raman", "Dermatology")]


class Invalid(Exception):
    """The request can't be accepted. Carries a message for the user."""

    def __init__(self, message, code=400):
        super().__init__(message)
        self.message, self.code = message, code


def create_app(db_path=None, now=datetime.now):
    """now is passed in so that the tests can fix the clock."""
    app = Flask(__name__, static_folder="static", static_url_path="")
    path = db_path or os.environ.get("DB_PATH", "clinic.db")

    def db():
        if "db" not in g:
            # isolation_level=None: transactions are opened by hand below
            g.db = sqlite3.connect(path, isolation_level=None, timeout=10)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def close_db(_error):
        if "db" in g:
            g.pop("db").close()

    with app.app_context():
        db().executescript(SCHEMA)
        db().executemany(
            "INSERT OR IGNORE INTO doctors (name, specialty) VALUES (?, ?)", DOCTORS)

    @app.errorhandler(Invalid)
    def handle_invalid(error):
        return jsonify(error=error.message), error.code

    def clean(data):
        """Check the submitted fields and work out the end time."""
        if not isinstance(data, dict):
            raise Invalid("Send the appointment as JSON.")
        patient = str(data.get("patient") or "").strip()
        phone = str(data.get("phone") or "").strip()
        reason = str(data.get("reason") or "").strip()
        if not 2 <= len(patient) <= 80:
            raise Invalid("Enter the patient's name (2 to 80 characters).")
        if not re.fullmatch(r"\+?[0-9 ()-]{7,20}", phone):
            raise Invalid("Enter a valid phone number.")
        if len(reason) > 300:
            raise Invalid("Keep the reason under 300 characters.")
        try:
            duration, doctor_id = int(data.get("duration")), int(data.get("doctor_id"))
            start = datetime.strptime(str(data.get("starts")), FMT)
        except (TypeError, ValueError):
            raise Invalid("Choose a doctor, a date and time, and a length.") from None
        if duration not in DURATIONS:
            raise Invalid("Length must be 15, 30, 45 or 60 minutes.")
        if start.minute % 15:
            raise Invalid("Appointments start on the quarter hour.")
        if start < now():
            raise Invalid("That time has already passed.")
        end = start + timedelta(minutes=duration)
        if start.weekday() == 6:
            raise Invalid("The clinic is closed on Sundays.")
        if (start.strftime("%H:%M") < OPEN or end.strftime("%H:%M") > CLOSE
                or end.date() != start.date()):
            raise Invalid(f"The clinic is open from {OPEN} to {CLOSE}.")
        if not db().execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone():
            raise Invalid("That doctor doesn't exist.")
        return dict(doctor_id=doctor_id, patient=patient, phone=phone, reason=reason,
                    starts=start.strftime(FMT), ends=end.strftime(FMT))

    def check_free(appt, ignore_id=0):
        """Refuse a booking that clashes for the doctor or for the patient.
        Two bookings overlap when each one starts before the other ends."""
        clash = db().execute(
            """SELECT starts, ends FROM appointments
               WHERE doctor_id = ? AND id != ? AND status != 'cancelled'
                 AND starts < ? AND ends > ?""",
            (appt["doctor_id"], ignore_id, appt["ends"], appt["starts"])).fetchone()
        if clash:
            raise Invalid("The doctor is already booked from "
                          f"{clash['starts'][11:]} to {clash['ends'][11:]}.", 409)
        # Name and phone together, because a family may share one phone number
        clash = db().execute(
            """SELECT a.starts, d.name FROM appointments a JOIN doctors d ON d.id = a.doctor_id
               WHERE lower(a.patient) = lower(?) AND a.phone = ? AND a.id != ?
                 AND a.status != 'cancelled' AND a.starts < ? AND a.ends > ?""",
            (appt["patient"], appt["phone"], ignore_id, appt["ends"], appt["starts"])).fetchone()
        if clash:
            raise Invalid("This patient is already booked with "
                          f"{clash['name']} at {clash['starts'][11:]}.", 409)

    def find(appt_id):
        row = db().execute(
            """SELECT a.*, d.name AS doctor, d.specialty FROM appointments a
               JOIN doctors d ON d.id = a.doctor_id WHERE a.id = ?""", (appt_id,)).fetchone()
        if not row:
            raise Invalid("Appointment not found.", 404)
        return dict(row)

    class Write:
        """Lock the database for the check and the save together, so two people
        can't both see a slot as free and both book it."""

        def __enter__(self):
            db().execute("BEGIN IMMEDIATE")

        def __exit__(self, error, *_):
            db().execute("ROLLBACK" if error else "COMMIT")

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/doctors")
    def doctors():
        return jsonify([dict(r) for r in db().execute("SELECT * FROM doctors ORDER BY name")])

    @app.get("/api/appointments")
    def list_appointments():
        where, args = ["1 = 1"], []
        for field, sql in (("date", "substr(a.starts, 1, 10) = ?"),
                           ("doctor_id", "a.doctor_id = ?"), ("status", "a.status = ?")):
            if request.args.get(field):
                where.append(sql)
                args.append(request.args[field])
        if request.args.get("q"):
            where.append("(instr(lower(a.patient), lower(?)) OR instr(a.phone, ?))")
            args += [request.args["q"].strip()] * 2
        rows = db().execute(
            f"""SELECT a.*, d.name AS doctor, d.specialty FROM appointments a
                JOIN doctors d ON d.id = a.doctor_id
                WHERE {' AND '.join(where)} ORDER BY a.starts, d.name""", args)
        return jsonify([dict(r) for r in rows])

    @app.post("/api/appointments")
    def create():
        appt = clean(request.get_json(silent=True))
        with Write():
            check_free(appt)
            new_id = db().execute(
                """INSERT INTO appointments (doctor_id, patient, phone, reason, starts, ends)
                   VALUES (:doctor_id, :patient, :phone, :reason, :starts, :ends)""",
                appt).lastrowid
        return jsonify(find(new_id)), 201

    @app.put("/api/appointments/<int:appt_id>")
    def update(appt_id):
        appt = clean(request.get_json(silent=True))
        with Write():
            if find(appt_id)["status"] != "booked":
                raise Invalid("Only booked appointments can be changed.", 409)
            check_free(appt, ignore_id=appt_id)
            db().execute(
                """UPDATE appointments SET doctor_id = :doctor_id, patient = :patient,
                   phone = :phone, reason = :reason, starts = :starts, ends = :ends
                   WHERE id = :id""", {**appt, "id": appt_id})
        return jsonify(find(appt_id))

    @app.patch("/api/appointments/<int:appt_id>/status")
    def set_status(appt_id):
        data = request.get_json(silent=True)
        status = data.get("status") if isinstance(data, dict) else None
        if status not in STATUSES:
            raise Invalid("Unknown status.")
        with Write():
            appt = find(appt_id)
            if status == "booked":
                check_free(appt, ignore_id=appt_id)   # the slot may have been taken since
            if status == "completed" and appt["starts"] > now().strftime(FMT):
                raise Invalid("This appointment hasn't started yet.", 409)
            db().execute("UPDATE appointments SET status = ? WHERE id = ?", (status, appt_id))
        return jsonify(find(appt_id))

    @app.get("/api/slots")
    def slots():
        """Free start times for one doctor on one day."""
        try:
            day = datetime.strptime(request.args["date"], "%Y-%m-%d")
            duration, doctor_id = int(request.args["duration"]), int(request.args["doctor_id"])
        except (KeyError, ValueError):
            raise Invalid("Send a doctor, a date and a length.") from None
        if duration not in DURATIONS:
            raise Invalid("Length must be 15, 30, 45 or 60 minutes.")
        if not db().execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone():
            raise Invalid("That doctor doesn't exist.")
        ignore = request.args.get("ignore", 0, type=int)
        busy = db().execute(
            """SELECT starts, ends FROM appointments WHERE doctor_id = ? AND id != ?
               AND status != 'cancelled' AND substr(starts, 1, 10) = ?""",
            (doctor_id, ignore, day.strftime("%Y-%m-%d"))).fetchall()
        free = []
        start = datetime.strptime(day.strftime("%Y-%m-%dT") + OPEN, FMT)
        close = datetime.strptime(day.strftime("%Y-%m-%dT") + CLOSE, FMT)
        while day.weekday() != 6 and start + timedelta(minutes=duration) <= close:
            s, e = start.strftime(FMT), (start + timedelta(minutes=duration)).strftime(FMT)
            if start >= now() and not any(b["starts"] < e and b["ends"] > s for b in busy):
                free.append(s[11:])
            start += timedelta(minutes=15)
        return jsonify(free)

    return app


if __name__ == "__main__":
    create_app().run(debug=False, port=5000)
