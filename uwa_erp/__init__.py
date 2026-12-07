"""UWA India Campus ERP – timetable, academic calendar and notifications."""
import os
import smtplib
import threading
import time
from email.message import EmailMessage

from flask import Flask

from . import db as dbmod
from . import services


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("ERP_SECRET_KEY", "dev-change-me"),
        DATABASE=os.environ.get("ERP_DATABASE", os.path.join(app.instance_path, "erp.sqlite3")),
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SMTP_HOST=os.environ.get("ERP_SMTP_HOST"),
        SMTP_PORT=int(os.environ.get("ERP_SMTP_PORT", "587")),
        SMTP_USER=os.environ.get("ERP_SMTP_USER"),
        SMTP_PASSWORD=os.environ.get("ERP_SMTP_PASSWORD"),
        SMTP_FROM=os.environ.get("ERP_SMTP_FROM", "erp-noreply@localhost"),
        START_SCHEDULER=False,
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)

    conn = dbmod.connect(app.config["DATABASE"])
    dbmod.init_db(conn)
    conn.close()
    app.teardown_appcontext(dbmod.close_db)

    if app.config["SMTP_HOST"]:
        services.set_mailer(_smtp_mailer(app.config))

    from .routes import bp
    app.register_blueprint(bp)

    @app.template_filter("nice_ts")
    def nice_ts(value):
        return (value or "").replace("T", " ")

    if app.config["START_SCHEDULER"]:
        start_scheduler(app)
    return app


def _smtp_mailer(cfg):
    def send(to, subject, body):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = cfg["SMTP_FROM"], to, f"[UWA India ERP] {subject}"
        msg.set_content(body)
        with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=10) as s:
            s.starttls()
            if cfg["SMTP_USER"]:
                s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
            s.send_message(msg)
    return send


def start_scheduler(app, interval=60):
    """Background thread delivering reminders and upcoming-class alerts."""
    def loop():
        while True:
            try:
                conn = dbmod.connect(app.config["DATABASE"])
                services.run_due_jobs(conn)
                conn.close()
            except Exception as exc:  # keep the scheduler alive
                app.logger.warning("scheduler error: %s", exc)
            time.sleep(interval)

    t = threading.Thread(target=loop, name="erp-scheduler", daemon=True)
    t.start()
    return t
