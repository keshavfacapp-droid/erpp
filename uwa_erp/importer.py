"""Bulk import of master data and timetables from CSV or Excel files."""
import io
from datetime import date, datetime, time

import pandas as pd
from werkzeug.security import generate_password_hash

from . import services

# kind -> (required columns, optional columns, help text)
TEMPLATES = {
    "users": (["username", "name", "role", "campus"], ["email", "department", "password"],
              "role: admin | hod | faculty | coordinator.  campus: Mumbai | Chennai | All. "
              "Password defaults to 'changeme' for new users."),
    "rooms": (["name", "campus"], ["building", "capacity"], "campus: Mumbai | Chennai"),
    "courses": (["code", "name", "campus"], ["faculty_username"], "faculty_username must exist in users"),
    "students": (["student_no", "name", "campus"], ["email", "program"],
                 "campus: Mumbai | Chennai. student_no must be unique."),
    "enrollments": (["student_no", "course_code"], ["campus"],
                    "One row per student per course. campus defaults to the student's campus. "
                    "Used to stop clashing classes for students taking both courses."),
    "timetable": (["course_code", "campus", "room", "date", "start_time", "end_time"],
                  ["faculty_username", "repeat_weeks", "notes"],
                  "date: YYYY-MM-DD, times: HH:MM (24h). repeat_weeks creates weekly copies."),
    "academic_calendar": (["title", "start_date", "type"], ["end_date", "campus", "description"],
                          "type: academic | exam | holiday.  campus: Mumbai | Chennai | All"),
    "holidays": (["title", "start_date"], ["end_date", "campus", "description"],
                 "campus: Mumbai | Chennai | All (default All)"),
}

SAMPLE_ROWS = {
    "users": ["jdoe,Dr. Jane Doe,faculty,Mumbai,jane.doe@example.edu,Computer Science,changeme"],
    "rooms": ["MUM-201,Mumbai,Academic Block A,60"],
    "courses": ["CS201,Data Structures,Mumbai,jdoe"],
    "students": ["24MUM0001,Aarav Sharma,Mumbai,aarav@example.edu,BSc Computer Science"],
    "enrollments": ["24MUM0001,CS201,Mumbai"],
    "timetable": ["CS201,Mumbai,MUM-201,2027-01-11,09:00,10:30,jdoe,12,Lecture"],
    "academic_calendar": ["Semester 1 begins,2027-01-11,academic,2027-01-11,All,First day of classes"],
    "holidays": ["Republic Day,2027-01-26,2027-01-26,All,National holiday"],
}


def template_csv(kind):
    req, opt, _ = TEMPLATES[kind]
    return ",".join(req + opt) + "\n" + "\n".join(SAMPLE_ROWS[kind]) + "\n"


def read_table(filename, data):
    name = (filename or "").lower()
    buf = io.BytesIO(data)
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        df = pd.read_excel(buf, dtype=object)
    elif name.endswith((".csv", ".txt")):
        df = pd.read_csv(buf, dtype=str, keep_default_na=False, skipinitialspace=True)
    else:
        raise ValueError("Upload a .csv, .xlsx or .xls file")
    df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]
    df = df.dropna(how="all")
    return df


def _clean(v):
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return v


def _str(v):
    v = _clean(v)
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _date(v):
    v = _clean(v)
    if v == "":
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if len(s) > 10 and s[4] == "-" and s[10] in " T":  # '2027-01-11 00:00:00'
        s = s[:10]
    for f in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    try:
        return pd.to_datetime(s, dayfirst=True).date()
    except Exception as exc:
        raise ValueError(f"Bad date '{s}'") from exc


def _time(v):
    v = _clean(v)
    if isinstance(v, time):
        return v.replace(second=0, microsecond=0)
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.time().replace(second=0, microsecond=0)
    if isinstance(v, (float, int)) and 0 <= float(v) < 1:  # Excel fraction of a day
        mins = round(float(v) * 24 * 60)
        return time(mins // 60, mins % 60)
    s = str(v).strip().upper()
    for f in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p", "%I %p"):
        try:
            return datetime.strptime(s, f).time()
        except ValueError:
            continue
    raise ValueError(f"Bad time '{v}'")


def _campus(v, allow_all=False):
    c = _str(v).title()
    if allow_all and c in ("", "All", "Both"):
        return "All"
    if c not in services.CAMPUSES:
        raise ValueError(f"campus must be Mumbai or Chennai{' or All' if allow_all else ''}, got '{_str(v)}'")
    return c


def import_rows(db, kind, df, actor):
    if kind not in TEMPLATES:
        raise ValueError(f"Unknown import type '{kind}'")
    req, _opt, _ = TEMPLATES[kind]
    missing = [c for c in req if c not in df.columns]
    if missing:
        raise ValueError(f"Missing column(s): {', '.join(missing)}")
    handler = globals()[f"_import_{kind}"]
    result = {"inserted": 0, "updated": 0, "errors": []}
    for idx, row in df.iterrows():
        line = int(idx) + 2  # header is line 1
        try:
            outcome = handler(db, row, actor)
            if isinstance(outcome, int):  # timetable rows can create several sessions
                result["inserted"] += outcome
            else:
                result[outcome] += 1
        except (ValueError, services.ScheduleError) as exc:
            result["errors"].append({"row": line, "error": getattr(exc, "message", str(exc))})
    db.commit()
    return result


def _upsert(db, table, key_cols, values):
    where = " AND ".join(f"{k}=?" for k in key_cols)
    existing = db.execute(f"SELECT id FROM {table} WHERE {where}", [values[k] for k in key_cols]).fetchone()
    if existing:
        sets = ", ".join(f"{k}=?" for k in values if k not in key_cols)
        if sets:
            db.execute(f"UPDATE {table} SET {sets} WHERE id=?",
                       [v for k, v in values.items() if k not in key_cols] + [existing["id"]])
        return "updated"
    cols = ", ".join(values)
    db.execute(f"INSERT INTO {table}({cols}) VALUES ({', '.join('?' * len(values))})", list(values.values()))
    return "inserted"


def _import_users(db, row, actor):
    role = _str(row["role"]).lower()
    if role in ("hod academic", "hod_academic"):
        role = "hod"
    if role not in ("admin", "hod", "faculty", "coordinator"):
        raise ValueError(f"Unknown role '{_str(row['role'])}'")
    if role == "admin" and actor["role"] != "admin":
        raise ValueError("Only an admin can import admin users")
    username = _str(row["username"]).lower()
    if not username:
        raise ValueError("username is empty")
    values = {"username": username, "name": _str(row["name"]), "role": role,
              "campus": _campus(row["campus"], allow_all=True),
              "email": _str(row.get("email")) or None, "department": _str(row.get("department")) or None}
    exists = db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
    pw = _str(row.get("password"))
    if pw or not exists:
        values["password_hash"] = generate_password_hash(pw or "changeme")
    return _upsert(db, "users", ["username"], values)


def _import_rooms(db, row, actor):
    cap = _str(row.get("capacity"))
    return _upsert(db, "rooms", ["name", "campus"], {
        "name": _str(row["name"]), "campus": _campus(row["campus"]),
        "building": _str(row.get("building")) or None, "capacity": int(float(cap)) if cap else None})


def _faculty_id(db, username):
    if not username:
        return None
    f = db.execute("SELECT id FROM users WHERE username=? AND role='faculty'", (username.lower(),)).fetchone()
    if not f:
        raise ValueError(f"Faculty '{username}' not found (import users first)")
    return f["id"]


def _import_courses(db, row, actor):
    return _upsert(db, "courses", ["code", "campus"], {
        "code": _str(row["code"]).upper(), "name": _str(row["name"]), "campus": _campus(row["campus"]),
        "faculty_id": _faculty_id(db, _str(row.get("faculty_username")))})


def _import_timetable(db, row, actor):
    campus = _campus(row["campus"])
    course = db.execute("SELECT * FROM courses WHERE code=? AND campus=?",
                        (_str(row["course_code"]).upper(), campus)).fetchone()
    if not course:
        raise ValueError(f"Course {_str(row['course_code'])} not found at {campus}")
    room = db.execute("SELECT * FROM rooms WHERE name=? AND campus=?", (_str(row["room"]), campus)).fetchone()
    if not room:
        raise ValueError(f"Room {_str(row['room'])} not found at {campus}")
    d = _date(row["date"])
    start = datetime.combine(d, _time(row["start_time"]))
    end = datetime.combine(d, _time(row["end_time"]))
    fid = _faculty_id(db, _str(row.get("faculty_username"))) or course["faculty_id"]
    rep = _str(row.get("repeat_weeks"))
    ids = services.schedule_class(db, course_id=course["id"], room_id=room["id"], start=start, end=end,
                            faculty_id=fid, repeat_weeks=int(float(rep)) if rep else 1,
                            notes=_str(row.get("notes")) or None, actor=actor)
    return len(ids)


def _import_students(db, row, actor):
    no = _str(row["student_no"]).upper()
    if not no:
        raise ValueError("student_no is empty")
    return _upsert(db, "students", ["student_no"], {
        "student_no": no, "name": _str(row["name"]), "campus": _campus(row["campus"]),
        "email": _str(row.get("email")) or None, "program": _str(row.get("program")) or None})


def _import_enrollments(db, row, actor):
    no = _str(row["student_no"]).upper()
    st = db.execute("SELECT * FROM students WHERE student_no=?", (no,)).fetchone()
    if not st:
        raise ValueError(f"Student {no} not found (import students first)")
    campus = _campus(row.get("campus")) if _str(row.get("campus")) else st["campus"]
    code = _str(row["course_code"]).upper()
    course = db.execute("SELECT id FROM courses WHERE code=? AND campus=?", (code, campus)).fetchone()
    if not course:
        raise ValueError(f"Course {code} not found at {campus}")
    cur = db.execute("INSERT OR IGNORE INTO enrollments(student_id, course_id) VALUES (?,?)",
                     (st["id"], course["id"]))
    return "inserted" if cur.rowcount else "updated"


def _calendar(db, row, type_):
    start = _date(row["start_date"])
    if not start:
        raise ValueError("start_date is empty")
    end = _date(row.get("end_date")) or start
    if end < start:
        raise ValueError("end_date is before start_date")
    return _upsert(db, "calendar_events", ["title", "start_date", "campus"], {
        "title": _str(row["title"]), "start_date": start.isoformat(), "end_date": end.isoformat(),
        "type": type_, "campus": _campus(row.get("campus"), allow_all=True),
        "description": _str(row.get("description")) or None})


def _import_academic_calendar(db, row, actor):
    t = _str(row["type"]).lower()
    if t not in ("academic", "exam", "holiday"):
        raise ValueError(f"type must be academic, exam or holiday, got '{t}'")
    return _calendar(db, row, t)


def _import_holidays(db, row, actor):
    return _calendar(db, row, "holiday")

