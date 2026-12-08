# UWA India Campus ERP

A Python (Flask + SQLite) web app for the **Mumbai** and **Chennai** campuses:

| Feature | Where |
|---|---|
| **Login page shows a live calendar** of the classes running right now, with course and room. Mumbai is blue, Chennai is orange. It also has a "Happening now" panel for each campus. | `/login` |
| **Faculty schedule and reschedule** their own classes. Select an empty slot, drag a class or click it to edit. Weekly repeats skip holidays. Room, faculty, holiday and **student** clashes are refused (see below). | Timetable |
| **Club coordinators request time** from a faculty member. The faculty member approves or declines, and both sides are notified. Approved time blocks the faculty member's calendar. | Club Requests |
| **HoD Academic sees who is free by hovering** over any date or time slot. Week and day views check 30-minute slots; month view checks the whole day (08:00–18:00). There is also a "Who's free?" range check. | Timetable |
| **Reminders and notifications**: the 🔔 bell gives in-app notifications. Reminders can be scheduled for yourself or one person; HoD and admin can also send them to a role, a campus or everyone. Faculty get an automatic alert 30 minutes before each class. E-mail is optional (SMTP). | 🔔 / Notifications |
| **Academic calendar and holidays calendar**: month and list views. Entries can apply to one campus or both, and holidays are shaded on the timetable. | Academic & Holidays |
| **CSV / Excel import** of users, rooms, courses, timetable, academic calendar and holidays, with downloadable templates and errors reported per row. | Import CSV / Excel (HoD/admin) |

## Run it

```bash
pip install -r requirements.txt
```

```bash
python run.py
```

Open http://127.0.0.1:5000. On first run an empty database is loaded with demo data:

| Role | Username | Password |
|---|---|---|
| HoD Academic | `hod` | `hod123` |
| Faculty (Mumbai) | `mehta`, `iyer`, `desai` | `faculty123` |
| Faculty (Chennai) | `krishnan`, `subramanian`, `fernandes` | `faculty123` |
| Club coordinator | `club`, `club.chennai` | `club123` |
| Administrator | `admin` | `admin123` |

Use `python run.py --no-demo` to start with an empty database. Use `python -m uwa_erp.seed --reset` to wipe it and reload the demo data. The demo holidays are sample fixed-date public holidays. Replace them with the institute's official list (`sample_data/holidays.csv` shows the format).

### Configuration (environment variables)

| Variable | Purpose |
|---|---|
| `ERP_SECRET_KEY` | **Set this in production** (session signing) |
| `ERP_DATABASE` | SQLite file path (default `instance/erp.sqlite3`) |
| `ERP_SMTP_HOST`, `ERP_SMTP_PORT`, `ERP_SMTP_USER`, `ERP_SMTP_PASSWORD`, `ERP_SMTP_FROM` | Turn on e-mail copies of notifications (users need an `email`) |

## Student clash rule

Upload **students** and **enrollments** (one row per student per course). Two classes of different courses can overlap at the same campus in different rooms only if **no enrolled student takes both courses**. Even one shared student blocks the class. The error names the other course and lists the affected student numbers, for example:

> 2 enrolled student(s) also take CS101 in MUM-101 (09:00–10:30): MUM-CS-001, MUM-CS-002

This applies to scheduling, rescheduling (including drag-and-drop) and timetable imports. Parallel sections of the *same* course are not checked against each other. A course with no enrollments uploaded never causes a student clash.

Demo data: the Mumbai CS, Business and Engineering cohorts take separate courses. Students `MUM-CS-001` and `MUM-CS-002` also take BUS120, so BUS120 can't run alongside CS101 or CS210, but ENG150 can.

## Importing data

Go to **Import CSV / Excel** (HoD or admin) and pick a type. Each type has a template you can download. Import in this order: users → rooms → courses → students → enrollments → timetable → academic calendar / holidays. Re-importing users, rooms, courses or calendar entries updates them rather than creating duplicates. Rows with problems, such as an unknown room or a clash, are listed and skipped, and the other rows are still imported.

`sample_data/` has an example of each file, plus `timetable.xlsx` as an Excel example. `timetable.csv` and `timetable.xlsx` hold the same rows, so import only one of them. Importing both gives clash errors, as it should.

## Tests

```bash
python -m pytest -q
```

## Layout

```
run.py                 start the server (+ reminder scheduler thread)
uwa_erp/
  __init__.py          app factory, SMTP mailer, scheduler
  db.py                SQLite schema
  services.py          scheduling, clash detection, availability, notifications
  importer.py          CSV / Excel import
  routes.py            pages + JSON API
  seed.py              demo data
  templates/, static/  UI (FullCalendar 6, served locally under static/vendor, MIT)
tests/test_app.py
sample_data/
```

All times are campus local time (IST). Both campuses share the IST time zone, so they are stored without an offset.
