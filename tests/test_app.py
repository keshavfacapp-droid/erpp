import os
from datetime import datetime, timedelta

import pytest

from uwa_erp import create_app, services
from uwa_erp.db import connect
from uwa_erp.seed import seed

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "sample_data")


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite3"), "SECRET_KEY": "t"})
    conn = connect(app.config["DATABASE"])
    seed(conn)
    conn.close()
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, username, password):
    return client.post("/login", data={"username": username, "password": password})


def db(app):
    return connect(app.config["DATABASE"])


def future_weekday(hour=8, days=2):
    d = datetime.now() + timedelta(days=days)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0)


def test_login_page_shows_public_calendar(client):
    r = client.get("/login")
    assert r.status_code == 200 and b"Live campus timetable" in r.data and b"Happening now" in r.data
    today = datetime.now().date()
    r = client.get(f"/api/public/events?start={today - timedelta(days=7)}&end={today + timedelta(days=7)}")
    events = r.get_json()
    classes = [e for e in events if e["extendedProps"]["kind"] == "class"]
    assert classes
    colours = {e["extendedProps"]["campus"]: e["backgroundColor"] for e in classes}
    assert colours["Mumbai"] != colours["Chennai"]
    assert all("·" in e["title"] for e in classes)  # "CODE · Room"


def test_bad_login(client):
    assert b"Invalid username" in login(client, "hod", "wrong").data


def test_faculty_schedule_and_reschedule(app, client):
    login(client, "mehta", "faculty123")
    lk = client.get("/api/lookups").get_json()
    assert {c["code"] for c in lk["courses"]} == {"CS101", "CS210"}  # only own courses
    course = lk["courses"][0]
    room = next(r for r in lk["rooms"] if r["campus"] == "Mumbai")
    start = future_weekday(7)
    r = client.post("/api/sessions", json={"course_id": course["id"], "room_id": room["id"],
                                           "start": services.fmt(start),
                                           "end": services.fmt(start + timedelta(minutes=50))})
    assert r.status_code == 201, r.get_json()
    sid = r.get_json()["created"][0]
    # Double booking the same room is refused.
    r = client.post("/api/sessions", json={"course_id": course["id"], "room_id": room["id"],
                                           "start": services.fmt(start), "end": services.fmt(start + timedelta(hours=1))})
    assert r.status_code == 409
    new_start = start + timedelta(hours=12)
    r = client.put(f"/api/sessions/{sid}", json={"start": services.fmt(new_start),
                                                 "end": services.fmt(new_start + timedelta(minutes=50)),
                                                 "reason": "travel"})
    assert r.status_code == 200 and r.get_json()["status"] == "rescheduled"
    # HoD was notified.
    c = db(app)
    hod = c.execute("SELECT id FROM users WHERE username='hod'").fetchone()[0]
    assert c.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND title LIKE 'Class rescheduled%'",
                     (hod,)).fetchone()[0] == 1


def test_faculty_cannot_touch_other_faculty_class(app, client):
    c = db(app)
    other = c.execute("""SELECT s.id FROM class_sessions s JOIN users u ON u.id=s.faculty_id
                         WHERE u.username='krishnan' LIMIT 1""").fetchone()[0]
    login(client, "mehta", "faculty123")
    s = future_weekday(19)
    r = client.put(f"/api/sessions/{other}", json={"start": services.fmt(s), "end": services.fmt(s + timedelta(hours=1))})
    assert r.status_code == 403


def test_coordinator_request_flow(app, client):
    login(client, "club", "club123")
    c = db(app)
    fac = c.execute("SELECT id FROM users WHERE username='desai'").fetchone()[0]
    s = future_weekday(18, days=3)
    r = client.post("/api/requests", json={"faculty_id": fac, "club_name": "Robotics", "purpose": "Judge",
                                           "start": services.fmt(s), "end": services.fmt(s + timedelta(hours=1))})
    assert r.status_code == 201
    rid = r.get_json()["id"]
    # coordinator cannot schedule classes
    assert client.post("/api/sessions", json={}).status_code == 403
    client.get("/logout")
    login(client, "mehta", "faculty123")  # not addressed to mehta
    assert client.post(f"/api/requests/{rid}/respond", json={"decision": "approve"}).status_code == 403
    client.get("/logout")
    login(client, "desai", "faculty123")
    assert client.post(f"/api/requests/{rid}/respond", json={"decision": "approve"}).status_code == 200
    # the approved slot now shows desai as busy
    client.get("/logout")
    login(client, "hod", "hod123")
    d = client.get(f"/api/faculty/free?start={services.fmt(s)}").get_json()
    assert "desai" not in [f["name"] for f in d["free"]]
    assert any("Robotics" in " ".join(b["reasons"]) for b in d["busy"])


def test_hod_free_faculty(app, client):
    login(client, "hod", "hod123")
    c = db(app)
    row = c.execute("""SELECT s.start, u.name FROM class_sessions s JOIN users u ON u.id=s.faculty_id
                       WHERE s.status!='cancelled' ORDER BY s.start DESC LIMIT 1""").fetchone()
    d = client.get(f"/api/faculty/free?start={row['start']}").get_json()
    assert row["name"] in [b["name"] for b in d["busy"]]
    assert row["name"] not in [f["name"] for f in d["free"]]
    assert len(d["free"]) + len(d["busy"]) == 6
    d = client.get(f"/api/faculty/free?start={row['start']}&campus=Chennai").get_json()
    assert all(f["campus"] == "Chennai" for f in d["free"] + d["busy"])


def test_reminders_and_auto_class_reminder(app, client):
    login(client, "hod", "hod123")
    r = client.post("/api/reminders", json={"title": "Submit grades", "target_type": "role", "target_value": "faculty"})
    assert r.status_code == 201
    c = db(app)
    assert c.execute("SELECT COUNT(*) FROM notifications WHERE title='⏰ Submit grades'").fetchone()[0] == 6
    # future reminder is not delivered yet
    later = services.fmt(datetime.now() + timedelta(days=1))
    client.post("/api/reminders", json={"title": "Later", "remind_at": later})
    assert c.execute("SELECT COUNT(*) FROM notifications WHERE title='⏰ Later'").fetchone()[0] == 0
    services.run_due_jobs(c, at=datetime.now() + timedelta(days=1, minutes=1))
    assert c.execute("SELECT COUNT(*) FROM notifications WHERE title='⏰ Later'").fetchone()[0] == 1
    # faculty cannot broadcast
    client.get("/logout")
    login(client, "mehta", "faculty123")
    assert client.post("/api/reminders", json={"title": "x", "target_type": "all"}).status_code == 403
    # upcoming-class reminder
    s = c.execute("SELECT start FROM class_sessions WHERE start > ? ORDER BY start LIMIT 1",
                  (services.fmt(datetime.now()),)).fetchone()[0]
    n = services.run_due_jobs(c, at=services.parse_ts(s) - timedelta(minutes=20))
    assert n >= 1
    assert services.run_due_jobs(c, at=services.parse_ts(s) - timedelta(minutes=20)) == 0  # not repeated


def test_import_csv_and_excel(app, client):
    login(client, "hod", "hod123")
    for kind in ("users", "rooms", "courses", "students", "enrollments", "timetable", "academic_calendar",
                 "holidays"):
        with open(os.path.join(SAMPLES, f"{kind}.csv"), "rb") as f:
            r = client.post("/import", data={"kind": kind, "file": (f, f"{kind}.csv")},
                            content_type="multipart/form-data", follow_redirects=True)
        assert r.status_code == 200
        assert b"0 error(s)" in r.data, (kind, r.data[:3000])
    c = db(app)
    assert c.execute("SELECT COUNT(*) FROM class_sessions s JOIN courses c ON c.id=s.course_id "
                     "WHERE c.code='CS305'").fetchone()[0] == 7
    # ENG310 runs Wednesdays; the 8-week series skips no holidays, CS305 (Tuesdays) skips Republic Day
    assert c.execute("SELECT COUNT(*) FROM class_sessions s JOIN courses c ON c.id=s.course_id "
                     "WHERE c.code='ENG310'").fetchone()[0] == 8
    # the Excel version of the same timetable clashes with what we just imported
    with open(os.path.join(SAMPLES, "timetable.xlsx"), "rb") as f:
        r = client.post("/import", data={"kind": "timetable", "file": (f, "timetable.xlsx")},
                        content_type="multipart/form-data")
    assert b"2 error(s)" in r.data and b"Room already booked" in r.data
    assert client.get("/import/template/timetable.csv").data.startswith(b"course_code,campus,room")


def test_excel_import_fresh(app, client):
    login(client, "hod", "hod123")
    for kind in ("users", "rooms", "courses"):
        with open(os.path.join(SAMPLES, f"{kind}.csv"), "rb") as f:
            client.post("/import", data={"kind": kind, "file": (f, f"{kind}.csv")}, content_type="multipart/form-data")
    with open(os.path.join(SAMPLES, "timetable.xlsx"), "rb") as f:
        r = client.post("/import", data={"kind": "timetable", "file": (f, "timetable.xlsx")},
                        content_type="multipart/form-data")
    assert b"15 added" in r.data  # 2 rows x 8 weeks minus Republic Day


def test_holiday_blocks_scheduling(app, client):
    login(client, "hod", "hod123")
    c = db(app)
    hol = c.execute("SELECT start_date FROM calendar_events WHERE type='holiday' AND campus='All' "
                    "AND start_date > date('now') ORDER BY start_date LIMIT 1").fetchone()[0]
    course = c.execute("SELECT id FROM courses LIMIT 1").fetchone()[0]
    room = c.execute("SELECT id FROM rooms LIMIT 1").fetchone()[0]
    r = client.post("/api/sessions", json={"course_id": course, "room_id": room,
                                           "start": f"{hol}T09:00", "end": f"{hol}T10:00"})
    assert r.status_code == 409 and "holiday" in r.get_json()["error"]


def test_pages_render_for_each_role(client):
    for u, p in (("admin", "admin123"), ("hod", "hod123"), ("mehta", "faculty123"), ("club", "club123")):
        login(client, u, p)
        for path in ("/dashboard", "/academic-calendar", "/requests", "/notifications"):
            assert client.get(path).status_code == 200, (u, path)
        assert client.get("/import").status_code == (200 if u in ("admin", "hod") else 403)
        client.get("/logout")


def _next_session(c, code, campus):
    return c.execute("""SELECT s.* FROM class_sessions s JOIN courses c ON c.id=s.course_id
                        JOIN rooms r ON r.id=s.room_id
                        WHERE c.code=? AND c.campus=? AND s.start>? ORDER BY s.start LIMIT 1""",
                     (code, campus, services.fmt(datetime.now() + timedelta(days=1)))).fetchone()


def _ids(c, code, campus, room):
    course = c.execute("SELECT id FROM courses WHERE code=? AND campus=?", (code, campus)).fetchone()[0]
    room = c.execute("SELECT id FROM rooms WHERE name=? AND campus=?", (room, campus)).fetchone()[0]
    return course, room


def test_shared_students_block_parallel_classes(app, client):
    """MUM-CS-001/002 take CS101 and BUS120, so BUS120 can't run alongside CS101."""
    c = db(app)
    cs101 = _next_session(c, "CS101", "Mumbai")
    course, room = _ids(c, "BUS120", "Mumbai", "MUM-102")
    login(client, "iyer", "faculty123")
    r = client.post("/api/sessions", json={"course_id": course, "room_id": room,
                                           "start": cs101["start"], "end": cs101["end"]})
    assert r.status_code == 409
    err = r.get_json()["error"]
    assert "2 enrolled student(s) also take CS101" in err and "MUM-CS-001" in err
    # Starting right after CS101 ends is fine.
    end = services.parse_ts(cs101["end"])
    r = client.post("/api/sessions", json={"course_id": course, "room_id": room, "start": services.fmt(end),
                                           "end": services.fmt(end + timedelta(minutes=30))})
    assert r.status_code == 201, r.get_json()
    # ...but rescheduling it back onto CS101 is refused too.
    sid = r.get_json()["created"][0]
    r = client.put(f"/api/sessions/{sid}", json={"start": cs101["start"], "end": cs101["end"]})
    assert r.status_code == 409 and "CS101" in r.get_json()["error"]


def test_no_shared_students_allows_parallel_classes(app, client):
    """Engineering students don't take CS101, so ENG150 may run in parallel in another room."""
    c = db(app)
    cs101 = _next_session(c, "CS101", "Mumbai")
    course, room = _ids(c, "ENG150", "Mumbai", "MUM-Seminar")
    login(client, "desai", "faculty123")
    r = client.post("/api/sessions", json={"course_id": course, "room_id": room,
                                           "start": cs101["start"], "end": cs101["end"]})
    assert r.status_code == 201, r.get_json()


def test_enrollment_import_creates_clash(app, client):
    c = db(app)
    cs101 = _next_session(c, "CS101", "Mumbai")
    course, room = _ids(c, "ENG150", "Mumbai", "MUM-Seminar")
    login(client, "hod", "hod123")
    csv = b"student_no,course_code,campus\nMUM-ENG-001,CS101,Mumbai\nNOPE-1,CS101,Mumbai\n"
    import io
    r = client.post("/import", data={"kind": "enrollments", "file": (io.BytesIO(csv), "e.csv")},
                    content_type="multipart/form-data")
    assert b"1 added" in r.data and b"NOPE-1 not found" in r.data
    r = client.post("/api/sessions", json={"course_id": course, "room_id": room,
                                           "start": cs101["start"], "end": cs101["end"]})
    assert r.status_code == 409 and "1 enrolled student(s) also take CS101" in r.get_json()["error"]
