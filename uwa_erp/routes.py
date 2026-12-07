from datetime import timedelta
from functools import wraps

from flask import (Blueprint, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash

from . import importer, services
from .db import get_db, rows
from .services import ScheduleError, parse_ts

bp = Blueprint("erp", __name__)

ROLE_LABELS = {"admin": "Administrator", "hod": "HoD Academic", "faculty": "Faculty",
               "coordinator": "Club Coordinator"}


# --------------------------------------------------------------------------
# Auth helpers
# --------------------------------------------------------------------------
@bp.before_app_request
def load_user():
    uid = session.get("uid")
    g.user = None
    if uid:
        r = get_db().execute("SELECT id, username, name, role, campus, email, department FROM users WHERE id=?",
                             (uid,)).fetchone()
        g.user = dict(r) if r else None


@bp.app_context_processor
def inject():
    unread = 0
    if g.get("user"):
        unread = get_db().execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0",
                                  (g.user["id"],)).fetchone()[0]
    return {"user": g.get("user"), "role_labels": ROLE_LABELS, "unread_count": unread,
            "campus_colors": services.CAMPUS_COLORS, "event_colors": services.EVENT_COLORS}


def login_required(roles=None):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not g.user:
                if request.path.startswith("/api/"):
                    return jsonify(error="Login required"), 401
                return redirect(url_for("erp.login", next=request.path))
            if roles and g.user["role"] not in roles:
                if request.path.startswith("/api/"):
                    return jsonify(error="Not permitted for your role"), 403
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def body():
    return request.get_json(silent=True) or request.form.to_dict()


def range_args():
    start = request.args.get("start") or services.fmt(services.now_local() - timedelta(days=7))
    end = request.args.get("end") or services.fmt(services.now_local() + timedelta(days=7))
    return services.fmt(parse_ts(start[:16] if "T" in start else start + "T00:00")), \
        services.fmt(parse_ts(end[:16] if "T" in end else end + "T00:00"))


@bp.errorhandler(ScheduleError)
def schedule_error(exc):
    return jsonify(error=exc.message), exc.status


@bp.errorhandler(ValueError)
def value_error(exc):
    if request.path.startswith("/api/"):
        return jsonify(error=str(exc)), 400
    raise exc


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
@bp.route("/", methods=["GET"])
def index():
    if g.user:
        return redirect(url_for("erp.dashboard"))
    return redirect(url_for("erp.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        u = get_db().execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if u and check_password_hash(u["password_hash"], password):
            session.clear()
            session["uid"] = u["id"]
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("erp.dashboard"))
        flash("Invalid username or password", "error")
    return render_template("login.html", now_classes=services.happening_now(get_db()),
                           now=services.now_local())


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("erp.login"))


@bp.route("/dashboard")
@login_required()
def dashboard():
    db = get_db()
    ctx = {"now_classes": services.happening_now(db)}
    if g.user["role"] in ("faculty", "hod", "admin"):
        ctx["pending_requests"] = db.execute(
            "SELECT COUNT(*) FROM time_requests WHERE status='pending'"
            + (" AND faculty_id=?" if g.user["role"] == "faculty" else ""),
            (g.user["id"],) if g.user["role"] == "faculty" else (),
        ).fetchone()[0]
    return render_template("dashboard.html", **ctx)


@bp.route("/academic-calendar")
@login_required()
def academic_calendar():
    db = get_db()
    events = rows(db.execute("SELECT * FROM calendar_events ORDER BY start_date"))
    return render_template("academic_calendar.html", events=events)


@bp.route("/requests")
@login_required()
def requests_page():
    db = get_db()
    q = """SELECT t.*, f.name AS faculty_name, f.campus AS faculty_campus, c.name AS coordinator_name
           FROM time_requests t JOIN users f ON f.id=t.faculty_id JOIN users c ON c.id=t.coordinator_id"""
    if g.user["role"] == "faculty":
        reqs = rows(db.execute(q + " WHERE t.faculty_id=? ORDER BY t.status='pending' DESC, t.start DESC",
                               (g.user["id"],)))
    elif g.user["role"] == "coordinator":
        reqs = rows(db.execute(q + " WHERE t.coordinator_id=? ORDER BY t.start DESC", (g.user["id"],)))
    else:
        reqs = rows(db.execute(q + " ORDER BY t.status='pending' DESC, t.start DESC"))
    faculty = rows(db.execute("SELECT id, name, campus, department FROM users WHERE role='faculty' ORDER BY campus, name"))
    return render_template("requests.html", reqs=reqs, faculty=faculty)


@bp.route("/notifications")
@login_required()
def notifications_page():
    db = get_db()
    notes = rows(db.execute("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 200",
                            (g.user["id"],)))
    reminders = rows(db.execute("SELECT * FROM reminders WHERE created_by=? ORDER BY remind_at DESC LIMIT 100",
                                (g.user["id"],)))
    users = rows(db.execute("SELECT id, username, name, role FROM users ORDER BY name"))
    return render_template("notifications.html", notes=notes, reminders=reminders, users=users)


@bp.route("/import", methods=["GET", "POST"])
@login_required(roles=("admin", "hod"))
def import_page():
    result = None
    if request.method == "POST":
        kind = request.form.get("kind")
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Choose a CSV or Excel file", "error")
        else:
            try:
                df = importer.read_table(f.filename, f.read())
                result = importer.import_rows(get_db(), kind, df, g.user)
                result["kind"] = kind
                flash(f"Imported {kind}: {result['inserted']} added, {result['updated']} updated, "
                      f"{len(result['errors'])} error(s)", "ok" if not result["errors"] else "warn")
            except ValueError as exc:
                flash(str(exc), "error")
            except Exception as exc:  # unreadable spreadsheet etc.
                flash(f"Could not read file: {exc}", "error")
    return render_template("import.html", templates=importer.TEMPLATES, result=result)


@bp.route("/import/template/<kind>.csv")
@login_required(roles=("admin", "hod"))
def import_template(kind):
    if kind not in importer.TEMPLATES:
        abort(404)
    return Response(importer.template_csv(kind), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={kind}_template.csv"})


# --------------------------------------------------------------------------
# JSON API – calendar
# --------------------------------------------------------------------------
def _feed_options():
    campuses = request.args.get("campuses", "Mumbai,Chennai").split(",")
    include = request.args.get("include", "classes,academic,holidays").split(",")
    return campuses, include


@bp.route("/api/public/events")
def api_public_events():
    """Read-only feed used by the login page (no login needed)."""
    start, end = range_args()
    campuses, include = _feed_options()
    return jsonify(services.calendar_feed(get_db(), start, end, campuses=campuses, include=include))


@bp.route("/api/now")
def api_now():
    return jsonify(services.happening_now(get_db()))


@bp.route("/api/events")
@login_required()
def api_events():
    start, end = range_args()
    campuses, include = _feed_options()
    mine = request.args.get("mine") == "1" and g.user["role"] == "faculty"
    return jsonify(services.calendar_feed(get_db(), start, end, campuses=campuses, include=include,
                                          user=g.user, faculty_id=g.user["id"] if mine else None))


@bp.route("/api/lookups")
@login_required()
def api_lookups():
    db = get_db()
    courses_q = "SELECT c.*, u.name AS faculty_name FROM courses c LEFT JOIN users u ON u.id=c.faculty_id"
    if g.user["role"] == "faculty":
        courses = rows(db.execute(courses_q + " WHERE c.faculty_id=? ORDER BY c.code", (g.user["id"],)))
    else:
        courses = rows(db.execute(courses_q + " ORDER BY c.campus, c.code"))
    return jsonify(
        courses=courses,
        rooms=rows(db.execute("SELECT * FROM rooms ORDER BY campus, name")),
        faculty=rows(db.execute("SELECT id, name, campus, department FROM users WHERE role='faculty' ORDER BY name")),
    )


@bp.route("/api/faculty/free")
@login_required(roles=("hod", "admin", "coordinator", "faculty"))
def api_faculty_free():
    start = parse_ts(request.args["start"])
    end = parse_ts(request.args["end"]) if request.args.get("end") else start + timedelta(minutes=30)
    return jsonify(services.faculty_availability(get_db(), start, end, request.args.get("campus")))


@bp.route("/api/rooms/free")
@login_required(roles=("hod", "admin", "faculty"))
def api_rooms_free():
    start, end = parse_ts(request.args["start"]), parse_ts(request.args["end"])
    return jsonify(services.free_rooms(get_db(), start, end, request.args.get("campus")))


# --------------------------------------------------------------------------
# JSON API – class scheduling
# --------------------------------------------------------------------------
@bp.route("/api/sessions", methods=["POST"])
@login_required(roles=("faculty", "hod", "admin"))
def api_create_session():
    d = body()
    ids = services.schedule_class(
        get_db(), course_id=int(d["course_id"]), room_id=int(d["room_id"]),
        start=parse_ts(d["start"]), end=parse_ts(d["end"]),
        faculty_id=g.user["id"] if g.user["role"] == "faculty" else (int(d["faculty_id"]) if d.get("faculty_id") else None),
        repeat_weeks=int(d.get("repeat_weeks") or 1), notes=d.get("notes"), actor=g.user,
        force=bool(d.get("force")) and g.user["role"] in ("hod", "admin"))
    return jsonify(created=ids), 201


@bp.route("/api/sessions/<int:sid>", methods=["GET"])
@login_required()
def api_get_session(sid):
    s = services.get_session(get_db(), sid)
    if not s:
        return jsonify(error="Not found"), 404
    return jsonify(s)


@bp.route("/api/sessions/<int:sid>", methods=["PUT", "PATCH"])
@login_required(roles=("faculty", "hod", "admin"))
def api_reschedule(sid):
    d = body()
    s = services.reschedule_class(get_db(), sid, start=parse_ts(d["start"]), end=parse_ts(d["end"]),
                                  room_id=d.get("room_id"), actor=g.user, reason=d.get("reason"),
                                  force=bool(d.get("force")) and g.user["role"] in ("hod", "admin"))
    return jsonify(s)


@bp.route("/api/sessions/<int:sid>", methods=["DELETE"])
@login_required(roles=("faculty", "hod", "admin"))
def api_cancel(sid):
    services.cancel_class(get_db(), sid, actor=g.user, reason=(request.get_json(silent=True) or {}).get("reason"))
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# JSON API – academic calendar / holidays
# --------------------------------------------------------------------------
@bp.route("/api/calendar-events", methods=["POST"])
@login_required(roles=("hod", "admin"))
def api_add_calendar_event():
    d = body()
    if d.get("type") not in ("academic", "exam", "holiday") or not d.get("title") or not d.get("start_date"):
        return jsonify(error="title, start_date and a valid type are required"), 400
    end = d.get("end_date") or d["start_date"]
    if end < d["start_date"]:
        return jsonify(error="end_date is before start_date"), 400
    campus = d.get("campus") or "All"
    if campus not in ("All", *services.CAMPUSES):
        return jsonify(error="Invalid campus"), 400
    db = get_db()
    cur = db.execute("""INSERT OR REPLACE INTO calendar_events(title, start_date, end_date, type, campus, description)
                        VALUES (?,?,?,?,?,?)""",
                     (d["title"], d["start_date"], end, d["type"], campus, d.get("description")))
    db.commit()
    return jsonify(id=cur.lastrowid), 201


@bp.route("/api/calendar-events/<int:eid>", methods=["DELETE"])
@login_required(roles=("hod", "admin"))
def api_delete_calendar_event(eid):
    db = get_db()
    db.execute("DELETE FROM calendar_events WHERE id=?", (eid,))
    db.commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# JSON API – club time requests
# --------------------------------------------------------------------------
@bp.route("/api/requests", methods=["POST"])
@login_required(roles=("coordinator",))
def api_create_request():
    d = body()
    for k in ("faculty_id", "club_name", "purpose", "start", "end"):
        if not d.get(k):
            return jsonify(error=f"{k} is required"), 400
    rid = services.create_time_request(get_db(), coordinator=g.user, faculty_id=int(d["faculty_id"]),
                                       club_name=d["club_name"].strip(), purpose=d["purpose"].strip(),
                                       start=parse_ts(d["start"]), end=parse_ts(d["end"]))
    return jsonify(id=rid), 201


@bp.route("/api/requests/<int:rid>/respond", methods=["POST"])
@login_required(roles=("faculty", "hod", "admin"))
def api_respond_request(rid):
    d = body()
    services.respond_time_request(get_db(), rid, actor=g.user, approve=d.get("decision") == "approve",
                                  note=d.get("note"))
    return jsonify(ok=True)


@bp.route("/api/requests/<int:rid>/withdraw", methods=["POST"])
@login_required(roles=("coordinator",))
def api_withdraw_request(rid):
    db = get_db()
    r = db.execute("SELECT * FROM time_requests WHERE id=? AND coordinator_id=?", (rid, g.user["id"])).fetchone()
    if not r or r["status"] != "pending":
        return jsonify(error="Only your own pending requests can be withdrawn"), 400
    db.execute("UPDATE time_requests SET status='withdrawn' WHERE id=?", (rid,))
    services.notify(db, r["faculty_id"], f"Request withdrawn: {r['club_name']}",
                    f"The request for {r['start'].replace('T', ' ')} was withdrawn.")
    db.commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------------
# JSON API – notifications & reminders
# --------------------------------------------------------------------------
@bp.route("/api/notifications")
@login_required()
def api_notifications():
    db = get_db()
    data = rows(db.execute("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 20",
                           (g.user["id"],)))
    unread = db.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0",
                        (g.user["id"],)).fetchone()[0]
    return jsonify(unread=unread, items=data)


@bp.route("/api/notifications/read", methods=["POST"])
@login_required()
def api_mark_read():
    d = body()
    db = get_db()
    if d.get("id"):
        db.execute("UPDATE notifications SET is_read=1 WHERE id=? AND user_id=?", (int(d["id"]), g.user["id"]))
    else:
        db.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (g.user["id"],))
    db.commit()
    return jsonify(ok=True)


@bp.route("/api/reminders", methods=["POST"])
@login_required()
def api_create_reminder():
    d = body()
    target_type = d.get("target_type") or "self"
    target_value = d.get("target_value") or None
    if target_type not in ("self", "user", "role", "campus", "all"):
        return jsonify(error="Invalid target"), 400
    # Only HoD/admin may broadcast; faculty may remind a single user (e.g. a coordinator).
    if target_type in ("role", "campus", "all") and g.user["role"] not in ("hod", "admin"):
        return jsonify(error="Only HoD Academic or admin can broadcast"), 403
    if target_type == "user" and g.user["role"] == "coordinator":
        return jsonify(error="Coordinators can set reminders for themselves only"), 403
    if not d.get("title"):
        return jsonify(error="title is required"), 400
    remind_at = parse_ts(d["remind_at"]) if d.get("remind_at") else services.now_local()
    db = get_db()
    cur = db.execute("""INSERT INTO reminders(created_by, title, body, remind_at, target_type, target_value)
                        VALUES (?,?,?,?,?,?)""",
                     (g.user["id"], d["title"], d.get("body"), services.fmt(remind_at), target_type, target_value))
    db.commit()
    services.run_due_jobs(db)  # deliver immediately if "send now"
    return jsonify(id=cur.lastrowid), 201
