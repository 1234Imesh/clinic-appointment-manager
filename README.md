# Clinic appointment manager

A small web app for a clinic's front desk. You can book, change, complete, cancel and search appointments, and a doctor can't be double-booked.

Python (Flask), SQLite and plain JavaScript. It needs Python 3.10 or newer.

## Run it

```
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # Mac or Linux
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. The database (`clinic.db`) is created on the first run with three made-up doctors.

## Run the tests

```
python -m unittest discover -s tests
```

## Rules

- Open Monday to Saturday, 09:00 to 17:00.
- Appointments last 15, 30, 45 or 60 minutes and start on the quarter hour.
- A cancelled appointment frees its slot. Undoing the cancellation fails if someone has taken the slot since.
- A patient (same name and phone) can't be booked with two doctors at the same time.
- An appointment can only be completed once its start time has passed.

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/api/doctors` | List doctors |
| GET | `/api/appointments` | List, filtered by `date`, `doctor_id`, `status` or `q` |
| POST | `/api/appointments` | Book |
| PUT | `/api/appointments/<id>` | Change |
| PATCH | `/api/appointments/<id>/status` | Set booked, completed or cancelled |
| GET | `/api/slots` | Free times for a doctor, date and length |

## Limits

There is no login or audit log, so don't use it with real patient data. Doctors and clinic hours are set in the code. An appointment whose time has passed can be completed or cancelled, but not edited.
