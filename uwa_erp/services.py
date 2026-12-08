"""Business rules: scheduling, conflict detection, faculty availability,
calendar feeds and notifications. Kept free of HTTP concerns so the importer,
the scheduler thread and the API can all share it."""
from datetime import datetime, timedelta

from .db import rows

CAMPUSES = ("Mumbai", "Chennai")
CAMPUS_COLORS = {"Mumbai": "#1d4ed8", "Chennai": "#c2410c"}
EVENT_COLORS = {"holiday": "#dc2626", "academic": "#7c3aed", "exam": "#0f766e",
                "request": "#a16207"}

TS_FMT = "%Y-%m-%dT%H:%M"


def now_local():
    return datetime.now().replace(second=0, microsecond=0)


def fmt(dt):
    return dt.strftime(TS_FMT)


def parse_ts(value):
    """Accept 'YYYY-MM-DDTHH:MM[:SS][offset]' or 'YYYY-MM-DD HH:MM'."""
    if isinstance(value, datetime):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    value = str(value).strip().replace(" ", "T")
    value = value[:16]
    return datetime.strptime(value, TS_FMT)


class ScheduleError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.message = message
        self.status = status


# --------------------------------------------------------------------------
# Conflicts
# --------------------------------------------------------------------------
def find_conflicts(db, start, end, room_id=None, faculty_id=None, exclude_session=None,
                   campus=None, course_id=None):
    """Return human-readable reasons why [start, end) cannot be booked."""
    s, e = fmt(start), fmt(end)
    problems = []
    excl = exclude_session or -1
    if course_id is not None:
        problems += student_clashes(db, course_id, start, end, campus, exclude_session)
    if room_id is not None:
        for r in db.execute(
            """SELECT c.code, s.start, s.end FROM class_sessions s JOIN courses c ON c.id=s.course_id
               WHERE s.room_id=? AND s.status!='cancelled' AND s.id!=? AND s.start<? AND s.end>?""",
            (room_id, excl, e, s),
        ):
            problems.append(f"Room already booked for {r['code']} ({r['start'][11:]}–{r['end'][11:]})")
    if faculty_id is not None:
        for r in db.execute(
            """SELECT c.code, s.start, s.end FROM class_sessions s JOIN courses c ON c.id=s.course_id
               WHERE s.faculty_id=? AND s.status!='cancelled' AND s.id!=? AND s.start<? AND s.end>?""",
            (faculty_id, excl, e, s),
        ):
            problems.append(f"Faculty already teaching {r['code']} ({r['start'][11:]}–{r['end'][11:]})")
        for r in db.execute(
            """SELECT club_name, start, end FROM time_requests
               WHERE faculty_id=? AND status='approved' AND start<? AND end>?""",
            (faculty_id, e, s),
        ):
            problems.append(f"Faculty committed to {r['club_name']} ({r['start'][11:]}–{r['end'][11:]})")
    for h in holidays_on(db, start.date(), campus):
        problems.append(f"{start.date().isoformat()} is a holiday: {h['title']}")
    return problems


def student_clashes(db, course_id, start, end, campus=None, exclude_session=None):
    """Classes of *other* courses at the same campus that overlap [start, end) and share
    at least one enrolled student with course_id. Overlapping classes whose students
    don't overlap are fine; parallel sections of the same course are not checked."""
    q = """SELECT s.id, c.code, r.name AS room, s.start, s.end,
                  COUNT(DISTINCT e2.student_id) AS shared,
                  GROUP_CONCAT(DISTINCT st.student_no) AS student_nos
           FROM class_sessions s
           JOIN courses c ON c.id=s.course_id
           JOIN rooms r ON r.id=s.room_id
           JOIN enrollments e2 ON e2.course_id=s.course_id
           JOIN enrollments e1 ON e1.student_id=e2.student_id AND e1.course_id=?
           JOIN students st ON st.id=e2.student_id
           WHERE s.status!='cancelled' AND s.id!=? AND s.course_id!=? AND s.start<? AND s.end>?"""
    args = [course_id, exclude_session or -1, course_id, fmt(end), fmt(start)]
    if campus:
        q += " AND r.campus=?"
        args.append(campus)
    out = []
    for r in db.execute(q + " GROUP BY s.id ORDER BY s.start", args):
        nos = sorted((r["student_nos"] or "").split(","))
        sample = ", ".join(nos[:5]) + (f" +{len(nos) - 5} more" if len(nos) > 5 else "")
        out.append(f"{r['shared']} enrolled student(s) also take {r['code']} in {r['room']} "
                   f"({r['start'][11:]}–{r['end'][11:]}): {sample}")
    return out


def holidays_on(db, day, campus=None):
    d = day.isoformat()
    q = "SELECT * FROM calendar_events WHERE type='holiday' AND start_date<=? AND end_date>=?"
    args = [d, d]
    if campus:
        q += " AND campus IN ('All', ?)"
        args.append(campus)
    return rows(db.execute(q, args))


# --------------------------------------------------------------------------
# Class sessions
# --------------------------------------------------------------------------
def schedule_class(db, *, course_id, room_id, start, end, faculty_id=None, repeat_weeks=1,
                   notes=None, actor=None, force=False):
    course = db.execute("SELECT * FROM courses WHERE id=?", (course_id,)).fetchone()
    room = db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
    if not course:
        raise ScheduleError("Unknown course", 400)
    if not room:
        raise ScheduleError("Unknown room", 400)
    if end <= start:
        raise ScheduleError("End time must be after start time", 400)
    faculty_id = faculty_id or course["faculty_id"]
    if not faculty_id:
        raise ScheduleError("Course has no faculty assigned", 400)
    if actor and actor["role"] == "faculty" and faculty_id != actor["id"]:
        raise ScheduleError("Faculty can only schedule their own classes", 403)

    repeat_weeks = max(1, min(int(repeat_weeks or 1), 52))
    planned = [(start + timedelta(weeks=i), end + timedelta(weeks=i)) for i in range(repeat_weeks)]
    if repeat_weeks > 1:  # a weekly series simply skips holiday weeks
        planned = [(s, e) for s, e in planned if not holidays_on(db, s.date(), room["campus"])]
        if not planned:
            raise ScheduleError("Every requested week falls on a holiday")
    if not force:
        for s, e in planned:
            problems = find_conflicts(db, s, e, room_id, faculty_id, campus=room["campus"],
                                      course_id=course_id)
            if problems:
                raise ScheduleError(f"{fmt(s)}: " + "; ".join(problems))
    ids = []
    for s, e in planned:
        cur = db.execute(
            "INSERT INTO class_sessions(course_id, room_id, faculty_id, start, end, notes) VALUES (?,?,?,?,?,?)",
            (course_id, room_id, faculty_id, fmt(s), fmt(e), notes),
        )
        ids.append(cur.lastrowid)
    db.commit()
    return ids


def get_session(db, session_id):
    r = db.execute(
        """SELECT s.*, c.code, c.name AS course_name, r.name AS room_name, r.campus,
                  u.name AS faculty_name
           FROM class_sessions s JOIN courses c ON c.id=s.course_id
           JOIN rooms r ON r.id=s.room_id JOIN users u ON u.id=s.faculty_id WHERE s.id=?""",
        (session_id,),
    ).fetchone()
    return dict(r) if r else None


def can_edit_session(user, sess):
    return user["role"] in ("admin", "hod") or (user["role"] == "faculty" and sess["faculty_id"] == user["id"])


def reschedule_class(db, session_id, *, start, end, room_id=None, actor, reason=None, force=False):
    sess = get_session(db, session_id)
    if not sess:
        raise ScheduleError("Class not found", 404)
    if not can_edit_session(actor, sess):
        raise ScheduleError("You can only reschedule your own classes", 403)
    if end <= start:
        raise ScheduleError("End time must be after start time", 400)
    room_id = int(room_id or sess["room_id"])
    room = db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
    if not room:
        raise ScheduleError("Unknown room", 400)
    if not force:
        problems = find_conflicts(db, start, end, room_id, sess["faculty_id"], session_id, room["campus"],
                                  course_id=sess["course_id"])
        if problems:
            raise ScheduleError("; ".join(problems))
    db.execute(
        "UPDATE class_sessions SET start=?, end=?, room_id=?, status='rescheduled', reminder_sent=0 WHERE id=?",
        (fmt(start), fmt(end), room_id, session_id),
    )
    msg = (f"{sess['code']} moved from {sess['start'].replace('T', ' ')} ({sess['room_name']}) "
           f"to {fmt(start).replace('T', ' ')} ({room['name']}, {room['campus']}).")
    if reason:
        msg += f" Reason: {reason}"
    if actor["id"] != sess["faculty_id"]:
        notify(db, sess["faculty_id"], f"Class rescheduled: {sess['code']}", msg, "/dashboard")
    notify_role(db, "hod", f"Class rescheduled: {sess['code']}", msg, exclude=actor["id"])
    db.commit()
    return get_session(db, session_id)


def cancel_class(db, session_id, *, actor, reason=None):
    sess = get_session(db, session_id)
    if not sess:
        raise ScheduleError("Class not found", 404)
    if not can_edit_session(actor, sess):
        raise ScheduleError("You can only cancel your own classes", 403)
    db.execute("UPDATE class_sessions SET status='cancelled' WHERE id=?", (session_id,))
    msg = f"{sess['code']} on {sess['start'].replace('T', ' ')} in {sess['room_name']} is cancelled."
    if reason:
        msg += f" Reason: {reason}"
    if actor["id"] != sess["faculty_id"]:
        notify(db, sess["faculty_id"], f"Class cancelled: {sess['code']}", msg)
    notify_role(db, "hod", f"Class cancelled: {sess['code']}", msg, exclude=actor["id"])
    db.commit()


# --------------------------------------------------------------------------
# Availability
# --------------------------------------------------------------------------
def faculty_availability(db, start, end, campus=None):
    """Split faculty into free / busy for [start, end)."""
    s, e = fmt(start), fmt(end)
    q = "SELECT id, name, campus, department, email FROM users WHERE role='faculty'"
    args = []
    if campus and campus != "All":
        q += " AND campus=?"
        args.append(campus)
    faculty = rows(db.execute(q + " ORDER BY name", args))
    busy = {}
    for r in db.execute(
        """SELECT s.faculty_id, c.code, r.name AS room, s.start, s.end FROM class_sessions s
           JOIN courses c ON c.id=s.course_id JOIN rooms r ON r.id=s.room_id
           WHERE s.status!='cancelled' AND s.start<? AND s.end>?""",
        (e, s),
    ):
        busy.setdefault(r["faculty_id"], []).append(
            f"Teaching {r['code']} in {r['room']} {r['start'][11:]}–{r['end'][11:]}")
    for r in db.execute(
        "SELECT faculty_id, club_name, start, end FROM time_requests WHERE status='approved' AND start<? AND end>?",
        (e, s),
    ):
        busy.setdefault(r["faculty_id"], []).append(
            f"{r['club_name']} {r['start'][11:]}–{r['end'][11:]}")
    free, occupied = [], []
    for f in faculty:
        if f["id"] in busy:
            occupied.append({**f, "reasons": busy[f["id"]]})
        else:
            free.append(f)
    hols = holidays_on(db, start.date(), campus if campus in CAMPUSES else None)
    return {"start": s, "end": e, "free": free, "busy": occupied,
            "holidays": [h["title"] + (f" ({h['campus']})" if h["campus"] != "All" else "") for h in hols]}


def free_rooms(db, start, end, campus=None):
    q = """SELECT * FROM rooms WHERE id NOT IN (
             SELECT room_id FROM class_sessions WHERE status!='cancelled' AND start<? AND end>?)"""
    args = [fmt(end), fmt(start)]
    if campus in CAMPUSES:
        q += " AND campus=?"
        args.append(campus)
    return rows(db.execute(q + " ORDER BY campus, name", args))


# --------------------------------------------------------------------------
# Calendar feed (FullCalendar event objects)
# --------------------------------------------------------------------------
def calendar_feed(db, start, end, *, campuses=CAMPUSES, include=("classes", "academic", "holidays"),
                  user=None, faculty_id=None):
    events = []
    campuses = [c for c in campuses if c in CAMPUSES] or list(CAMPUSES)
    ph = ",".join("?" * len(campuses))
    if "classes" in include:
        q = f"""SELECT s.*, c.code, c.name AS course_name, r.name AS room_name, r.campus,
                       r.building, u.name AS faculty_name,
                       (SELECT COUNT(*) FROM enrollments en WHERE en.course_id=s.course_id) AS enrolled
                FROM class_sessions s JOIN courses c ON c.id=s.course_id
                JOIN rooms r ON r.id=s.room_id JOIN users u ON u.id=s.faculty_id
                WHERE s.status!='cancelled' AND s.start<? AND s.end>? AND r.campus IN ({ph})"""
        args = [end, start, *campuses]
        if faculty_id:
            q += " AND s.faculty_id=?"
            args.append(faculty_id)
        for r in db.execute(q, args):
            editable = bool(user) and can_edit_session(user, r)
            events.append({
                "id": f"s{r['id']}",
                "title": f"{r['code']} · {r['room_name']}",
                "start": r["start"], "end": r["end"],
                "backgroundColor": CAMPUS_COLORS[r["campus"]],
                "borderColor": "#111827" if r["status"] == "rescheduled" else CAMPUS_COLORS[r["campus"]],
                "editable": editable,
                "extendedProps": {
                    "kind": "class", "session_id": r["id"], "code": r["code"],
                    "course": r["course_name"], "room": r["room_name"], "room_id": r["room_id"],
                    "building": r["building"], "campus": r["campus"], "faculty": r["faculty_name"],
                    "faculty_id": r["faculty_id"], "status": r["status"], "notes": r["notes"],
                    "enrolled": r["enrolled"],
                    "can_edit": editable,
                },
            })
    types = []
    if "academic" in include:
        types += ["academic", "exam"]
    if "holidays" in include:
        types.append("holiday")
    if types:
        tph = ",".join("?" * len(types))
        q = f"""SELECT * FROM calendar_events WHERE type IN ({tph}) AND start_date<=? AND end_date>=?
                AND campus IN ('All', {ph})"""
        for r in db.execute(q, [*types, end[:10], start[:10], *campuses]):
            end_excl = (datetime.strptime(r["end_date"], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
            label = r["title"] + ("" if r["campus"] == "All" else f" ({r['campus']})")
            base = {"id": f"e{r['id']}", "title": label, "start": r["start_date"], "end": end_excl,
                    "allDay": True, "color": EVENT_COLORS[r["type"]],
                    "extendedProps": {"kind": r["type"], "campus": r["campus"],
                                      "description": r["description"]}}
            events.append(base)
            if r["type"] == "holiday":  # also shade the day in time-grid views
                events.append({**base, "id": f"bg{r['id']}", "title": "", "display": "background",
                               "color": "#fecaca"})
    if user and "classes" in include and user["role"] in ("faculty", "coordinator", "hod", "admin"):
        q = """SELECT t.*, u.name AS faculty_name, c.name AS coordinator_name FROM time_requests t
               JOIN users u ON u.id=t.faculty_id JOIN users c ON c.id=t.coordinator_id
               WHERE t.status='approved' AND t.start<? AND t.end>?"""
        args = [end, start]
        if user["role"] == "faculty":
            q += " AND t.faculty_id=?"
            args.append(user["id"])
        elif user["role"] == "coordinator":
            q += " AND t.coordinator_id=?"
            args.append(user["id"])
        for r in db.execute(q, args):
            events.append({
                "id": f"r{r['id']}", "title": f"{r['club_name']} · {r['faculty_name']}",
                "start": r["start"], "end": r["end"], "color": EVENT_COLORS["request"],
                "extendedProps": {"kind": "request", "purpose": r["purpose"],
                                  "faculty": r["faculty_name"], "coordinator": r["coordinator_name"]},
            })
    return events


def happening_now(db, at=None):
    at = fmt(at or now_local())
    return rows(db.execute(
        """SELECT s.id, s.start, s.end, c.code, c.name AS course_name, r.name AS room_name,
                  r.building, r.campus, u.name AS faculty_name
           FROM class_sessions s JOIN courses c ON c.id=s.course_id JOIN rooms r ON r.id=s.room_id
           JOIN users u ON u.id=s.faculty_id
           WHERE s.status!='cancelled' AND s.start<=? AND s.end>? ORDER BY r.campus, s.start""",
        (at, at),
    ))


# --------------------------------------------------------------------------
# Time requests from club coordinators
# --------------------------------------------------------------------------
def create_time_request(db, *, coordinator, faculty_id, club_name, purpose, start, end):
    fac = db.execute("SELECT * FROM users WHERE id=? AND role='faculty'", (faculty_id,)).fetchone()
    if not fac:
        raise ScheduleError("Unknown faculty member", 400)
    if end <= start:
        raise ScheduleError("End time must be after start time", 400)
    if start < now_local():
        raise ScheduleError("Requested time is in the past", 400)
    cur = db.execute(
        """INSERT INTO time_requests(coordinator_id, faculty_id, club_name, purpose, start, end, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (coordinator["id"], faculty_id, club_name, purpose, fmt(start), fmt(end), fmt(now_local())),
    )
    clash = find_conflicts(db, start, end, faculty_id=faculty_id)
    body = (f"{coordinator['name']} ({club_name}) requests your time on "
            f"{fmt(start).replace('T', ' ')}–{fmt(end)[11:]}: {purpose}")
    if clash:
        body += " ⚠ Clashes with: " + "; ".join(clash)
    notify(db, faculty_id, f"Time request from {club_name}", body, "/requests")
    db.commit()
    return cur.lastrowid


def respond_time_request(db, request_id, *, actor, approve, note=None):
    req = db.execute("SELECT * FROM time_requests WHERE id=?", (request_id,)).fetchone()
    if not req:
        raise ScheduleError("Request not found", 404)
    if actor["role"] == "faculty" and req["faculty_id"] != actor["id"]:
        raise ScheduleError("This request is not addressed to you", 403)
    if actor["role"] not in ("faculty", "hod", "admin"):
        raise ScheduleError("Not allowed", 403)
    if req["status"] != "pending":
        raise ScheduleError(f"Request already {req['status']}", 400)
    if approve:
        problems = find_conflicts(db, parse_ts(req["start"]), parse_ts(req["end"]),
                                  faculty_id=req["faculty_id"])
        if problems:
            raise ScheduleError("Cannot approve: " + "; ".join(problems))
    status = "approved" if approve else "declined"
    db.execute("UPDATE time_requests SET status=?, response_note=? WHERE id=?", (status, note, request_id))
    body = f"Your request for {req['start'].replace('T', ' ')}–{req['end'][11:]} was {status}."
    if note:
        body += f" Note: {note}"
    notify(db, req["coordinator_id"], f"{req['club_name']}: request {status}", body, "/requests")
    db.commit()


# --------------------------------------------------------------------------
# Notifications & reminders
# --------------------------------------------------------------------------
_mailer = None


def set_mailer(fn):
    """fn(to_address, subject, body) – installed by the app when SMTP is configured."""
    global _mailer
    _mailer = fn


def notify(db, user_id, title, body=None, link=None):
    db.execute("INSERT INTO notifications(user_id, title, body, link, created_at) VALUES (?,?,?,?,?)",
               (user_id, title, body, link, fmt(now_local())))
    if _mailer:
        u = db.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
        if u and u["email"]:
            try:
                _mailer(u["email"], title, body or "")
            except Exception:  # e-mail is best effort; in-app notification is the record
                pass


def notify_role(db, role, title, body=None, link=None, exclude=None):
    for u in db.execute("SELECT id FROM users WHERE role=?", (role,)).fetchall():
        if u["id"] != exclude:
            notify(db, u["id"], title, body, link)


def reminder_recipients(db, target_type, target_value, creator_id):
    if target_type == "self":
        return [creator_id]
    if target_type == "user":
        return [r["id"] for r in db.execute("SELECT id FROM users WHERE id=? OR username=?",
                                             (target_value, target_value))]
    if target_type == "role":
        return [r["id"] for r in db.execute("SELECT id FROM users WHERE role=?", (target_value,))]
    if target_type == "campus":
        return [r["id"] for r in db.execute("SELECT id FROM users WHERE campus IN (?, 'All')",
                                             (target_value,))]
    return [r["id"] for r in db.execute("SELECT id FROM users")]


def run_due_jobs(db, at=None, class_lead_minutes=30):
    """Deliver due reminders and auto-remind faculty of upcoming classes.
    Called every minute by the scheduler thread; safe to call repeatedly."""
    at = at or now_local()
    delivered = 0
    for r in db.execute("SELECT * FROM reminders WHERE sent=0 AND remind_at<=?", (fmt(at),)).fetchall():
        for uid in reminder_recipients(db, r["target_type"], r["target_value"], r["created_by"]):
            notify(db, uid, "⏰ " + r["title"], r["body"], "/notifications")
            delivered += 1
        db.execute("UPDATE reminders SET sent=1 WHERE id=?", (r["id"],))
    horizon = fmt(at + timedelta(minutes=class_lead_minutes))
    for s in db.execute(
        """SELECT s.id, s.faculty_id, s.start, c.code, r.name AS room, r.campus FROM class_sessions s
           JOIN courses c ON c.id=s.course_id JOIN rooms r ON r.id=s.room_id
           WHERE s.status!='cancelled' AND s.reminder_sent=0 AND s.start>? AND s.start<=?""",
        (fmt(at), horizon),
    ).fetchall():
        notify(db, s["faculty_id"], f"Upcoming class: {s['code']}",
               f"{s['code']} starts at {s['start'][11:]} in {s['room']} ({s['campus']} campus).", "/dashboard")
        db.execute("UPDATE class_sessions SET reminder_sent=1 WHERE id=?", (s["id"],))
        delivered += 1
    db.commit()
    return delivered
