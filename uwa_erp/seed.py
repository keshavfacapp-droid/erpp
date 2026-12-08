"""Demo data so the calendar has something to show on first run.

    python -m uwa_erp.seed            # seed the default database (only if empty)
    python -m uwa_erp.seed --reset    # wipe and re-seed
"""
import argparse
import os
from datetime import date, datetime, time, timedelta

from werkzeug.security import generate_password_hash

from . import create_app, services
from .db import connect, init_db

USERS = [
    # username, name, role, campus, department, password
    ("admin", "System Administrator", "admin", "All", None, "admin123"),
    ("hod", "Prof. Anita Rao (HoD Academic)", "hod", "All", "Academic Office", "hod123"),
    ("mehta", "Dr. Rohan Mehta", "faculty", "Mumbai", "Computer Science", "faculty123"),
    ("iyer", "Dr. Kavya Iyer", "faculty", "Mumbai", "Business", "faculty123"),
    ("desai", "Prof. Sameer Desai", "faculty", "Mumbai", "Engineering", "faculty123"),
    ("krishnan", "Dr. Lakshmi Krishnan", "faculty", "Chennai", "Data Science", "faculty123"),
    ("subramanian", "Dr. Arjun Subramanian", "faculty", "Chennai", "Engineering", "faculty123"),
    ("fernandes", "Dr. Maria Fernandes", "faculty", "Chennai", "Business", "faculty123"),
    ("club", "Neha Shah (Tech Club)", "coordinator", "Mumbai", "Student Clubs", "club123"),
    ("club.chennai", "Vikram Natarajan (Cultural Club)", "coordinator", "Chennai", "Student Clubs", "club123"),
]

ROOMS = [
    ("MUM-101", "Mumbai", "Academic Block A", 80), ("MUM-102", "Mumbai", "Academic Block A", 40),
    ("MUM-Lab1", "Mumbai", "Innovation Lab", 30), ("MUM-Seminar", "Mumbai", "Block B", 25),
    ("CHN-G01", "Chennai", "Main Building", 90), ("CHN-G02", "Chennai", "Main Building", 45),
    ("CHN-Lab2", "Chennai", "Tech Wing", 30), ("CHN-Seminar", "Chennai", "Tech Wing", 25),
]

COURSES = [
    # code, name, campus, faculty username
    ("CS101", "Introduction to Programming", "Mumbai", "mehta"),
    ("CS210", "Data Structures", "Mumbai", "mehta"),
    ("BUS120", "Principles of Management", "Mumbai", "iyer"),
    ("BUS230", "Business Analytics", "Mumbai", "iyer"),
    ("ENG150", "Engineering Mathematics", "Mumbai", "desai"),
    ("DS101", "Foundations of Data Science", "Chennai", "krishnan"),
    ("DS220", "Machine Learning", "Chennai", "krishnan"),
    ("ENG150", "Engineering Mathematics", "Chennai", "subramanian"),
    ("ENG240", "Thermodynamics", "Chennai", "subramanian"),
    ("BUS120", "Principles of Management", "Chennai", "fernandes"),
]

# weekday (0=Mon), start hour, duration minutes, course code, campus, room
WEEKLY = [
    (0, 9, 90, "CS101", "Mumbai", "MUM-101"), (0, 11, 90, "BUS120", "Mumbai", "MUM-102"),
    (0, 14, 120, "ENG150", "Mumbai", "MUM-101"), (0, 16, 90, "CS210", "Mumbai", "MUM-Lab1"),
    (1, 10, 90, "BUS230", "Mumbai", "MUM-Seminar"), (1, 13, 90, "CS210", "Mumbai", "MUM-Lab1"),
    (2, 9, 90, "CS101", "Mumbai", "MUM-101"), (2, 15, 90, "BUS120", "Mumbai", "MUM-102"),
    (3, 11, 120, "ENG150", "Mumbai", "MUM-101"), (4, 10, 90, "BUS230", "Mumbai", "MUM-102"),
    (0, 9, 90, "DS101", "Chennai", "CHN-G01"), (0, 12, 90, "ENG150", "Chennai", "CHN-G02"),
    (0, 15, 120, "DS220", "Chennai", "CHN-Lab2"), (1, 9, 90, "BUS120", "Chennai", "CHN-G02"),
    (1, 14, 90, "ENG240", "Chennai", "CHN-G01"), (2, 11, 90, "DS220", "Chennai", "CHN-Lab2"),
    (3, 9, 90, "DS101", "Chennai", "CHN-G01"), (3, 14, 90, "BUS120", "Chennai", "CHN-Seminar"),
    (4, 11, 120, "ENG240", "Chennai", "CHN-G01"), (4, 15, 90, "ENG150", "Chennai", "CHN-G02"),
]

# Student cohorts: (campus, prefix, program, how many, courses). Cohorts mostly take
# disjoint courses, so their classes may run in parallel; the "cross" students below
# link two cohorts, so those courses must not overlap.
COHORTS = [
    ("Mumbai", "CS", "BSc Computer Science", 12, ["CS101", "CS210"]),
    ("Mumbai", "BUS", "BCom Business", 12, ["BUS120", "BUS230"]),
    ("Mumbai", "ENG", "BEng Engineering", 10, ["ENG150"]),
    ("Chennai", "DS", "BSc Data Science", 12, ["DS101", "DS220"]),
    ("Chennai", "ENG", "BEng Engineering", 10, ["ENG150", "ENG240"]),
    ("Chennai", "BUS", "BCom Business", 10, ["BUS120"]),
]
CROSS = [("Mumbai", "CS", 1, "BUS120"), ("Mumbai", "CS", 2, "BUS120"), ("Chennai", "DS", 1, "BUS120")]

FIRST = ["Aarav", "Diya", "Ishaan", "Ananya", "Kabir", "Meera", "Rohan", "Saanvi", "Vivaan", "Anika",
         "Arjun", "Kavya", "Aditya", "Priya", "Karthik", "Nila"]
LAST = ["Sharma", "Iyer", "Patel", "Reddy", "Nair", "Gupta", "Menon", "Joshi", "Rao", "Khan"]


def student_no(campus, prefix, i):
    return f"{campus[:3].upper()}-{prefix}-{i:03d}"


# Fixed-date public holidays (sample – check against the institute's official list).
HOLIDAYS = [
    ("Christmas", "12-25", "All"), ("New Year's Day", "01-01", "All"), ("Republic Day", "01-26", "All"),
    ("Tamil New Year", "04-14", "Chennai"), ("Maharashtra Day", "05-01", "Mumbai"),
    ("Independence Day", "08-15", "All"), ("Gandhi Jayanti", "10-02", "All"),
]


def seed(conn, weeks=6):
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return False
    uid = {}
    for u, name, role, campus, dept, pw in USERS:
        cur = conn.execute(
            "INSERT INTO users(username, password_hash, name, role, campus, email, department) VALUES (?,?,?,?,?,?,?)",
            (u, generate_password_hash(pw), name, role, campus, None, dept))
        uid[u] = cur.lastrowid
    room_id = {}
    for name, campus, building, cap in ROOMS:
        room_id[(name, campus)] = conn.execute(
            "INSERT INTO rooms(name, campus, building, capacity) VALUES (?,?,?,?)",
            (name, campus, building, cap)).lastrowid
    course_id = {}
    for code, name, campus, fac in COURSES:
        course_id[(code, campus)] = conn.execute(
            "INSERT INTO courses(code, name, campus, faculty_id) VALUES (?,?,?,?)",
            (code, name, campus, uid[fac])).lastrowid

    n = 0
    for campus, prefix, program, count, courses in COHORTS:
        for i in range(1, count + 1):
            name = f"{FIRST[n % len(FIRST)]} {LAST[(n * 3) % len(LAST)]}"
            n += 1
            sid = conn.execute("INSERT INTO students(student_no, name, campus, program) VALUES (?,?,?,?)",
                               (student_no(campus, prefix, i), name, campus, program)).lastrowid
            for code in courses:
                conn.execute("INSERT INTO enrollments VALUES (?,?)", (sid, course_id[(code, campus)]))
    for campus, prefix, i, code in CROSS:
        sid = conn.execute("SELECT id FROM students WHERE student_no=?",
                           (student_no(campus, prefix, i),)).fetchone()[0]
        conn.execute("INSERT INTO enrollments VALUES (?,?)", (sid, course_id[(code, campus)]))

    today = date.today()
    for year in (today.year, today.year + 1):
        for title, md, campus in HOLIDAYS:
            d = f"{year}-{md}"
            conn.execute("INSERT OR IGNORE INTO calendar_events(title, start_date, end_date, type, campus, description)"
                         " VALUES (?,?,?,'holiday',?,?)", (title, d, d, campus, "Public holiday (sample data)"))

    monday = today - timedelta(days=today.weekday())
    acad = [
        ("Mid-semester review week", monday + timedelta(days=7), monday + timedelta(days=11), "academic", "All"),
        ("Last day to drop units", monday + timedelta(days=3), None, "academic", "All"),
        ("End-of-semester examinations", monday + timedelta(days=28), monday + timedelta(days=39), "exam", "All"),
        ("Orientation – new intake", monday + timedelta(days=45), monday + timedelta(days=46), "academic", "Chennai"),
        ("Industry day", monday + timedelta(days=17), None, "academic", "Mumbai"),
    ]
    for title, s, e, t, campus in acad:
        conn.execute("INSERT INTO calendar_events(title, start_date, end_date, type, campus) VALUES (?,?,?,?,?)",
                     (title, s.isoformat(), (e or s).isoformat(), t, campus))
    conn.commit()

    # Timetable: previous week + the next few weeks, skipping holidays.
    for w in range(-1, weeks):
        for wd, hour, mins, code, campus, room in WEEKLY:
            day = monday + timedelta(weeks=w, days=wd)
            if services.holidays_on(conn, day, campus):
                continue
            start = datetime.combine(day, time(hour))
            cid = course_id[(code, campus)]
            fid = conn.execute("SELECT faculty_id FROM courses WHERE id=?", (cid,)).fetchone()[0]
            conn.execute("INSERT INTO class_sessions(course_id, room_id, faculty_id, start, end) VALUES (?,?,?,?,?)",
                         (cid, room_id[(room, campus)], fid, services.fmt(start),
                          services.fmt(start + timedelta(minutes=mins))))

    # One class running right now (if within teaching hours) so the login page has a live example.
    now = services.now_local()
    if 7 <= now.hour < 20 and not services.holidays_on(conn, now.date()):
        s = now.replace(minute=0)
        e = s + timedelta(hours=1, minutes=30)
        for code, campus, room in (("CS210", "Mumbai", "MUM-Seminar"), ("DS101", "Chennai", "CHN-Seminar")):
            cid = course_id[(code, campus)]
            fid = conn.execute("SELECT faculty_id FROM courses WHERE id=?", (cid,)).fetchone()[0]
            if not services.find_conflicts(conn, s, e, room_id[(room, campus)], fid, campus=campus,
                                           course_id=cid):
                conn.execute("INSERT INTO class_sessions(course_id, room_id, faculty_id, start, end, notes) "
                             "VALUES (?,?,?,?,?,'Extra tutorial')",
                             (cid, room_id[(room, campus)], fid, services.fmt(s), services.fmt(e)))

    # A pending club request and a welcome notification.
    start = datetime.combine(monday + timedelta(days=10), time(17))
    conn.execute("""INSERT INTO time_requests(coordinator_id, faculty_id, club_name, purpose, start, end, created_at)
                    VALUES (?,?,?,?,?,?,?)""",
                 (uid["club"], uid["mehta"], "Tech Club", "Mentor the hackathon kick-off session",
                  services.fmt(start), services.fmt(start + timedelta(hours=1)), services.fmt(now)))
    services.notify(conn, uid["mehta"], "Time request from Tech Club",
                    "Neha Shah (Tech Club) requests your time for the hackathon kick-off.", "/requests")
    for u in uid.values():
        services.notify(conn, u, "Welcome to the UWA India Campus ERP",
                        "Timetables for Mumbai and Chennai campuses, the academic calendar and holidays are now online.")
    conn.commit()
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete the database first")
    args = ap.parse_args()
    app = create_app()
    path = app.config["DATABASE"]
    if args.reset and os.path.exists(path):
        os.remove(path)
    conn = connect(path)
    init_db(conn)
    print("Seeded demo data." if seed(conn) else "Database already has data – use --reset to start over.")
    print(f"Database: {path}")


if __name__ == "__main__":
    main()
