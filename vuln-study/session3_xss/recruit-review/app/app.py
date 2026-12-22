import os
import re
import secrets
import sqlite3
from datetime import datetime
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "recruit.db"))
FLAG = os.getenv("FLAG", "ASC{0n3rr0r_r34d5_th3_4dm1n_c00k13}")
BOT_URL = os.getenv("BOT_URL", "http://127.0.0.1:3000")
# 운영진 봇이 접속할 때 사용하는 내부(게이트웨이) 주소입니다.
REVIEW_BASE = os.getenv("REVIEW_BASE", "http://gateway:8080")
ADMIN_BOT_TOKEN = os.getenv("ADMIN_BOT_TOKEN", "local-admin-bot-token")
MAX_INTRO_LENGTH = 4000


app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY", "local-development-secret"),
    SESSION_COOKIE_NAME="recruit_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)


def get_db():
    """요청마다 사용할 SQLite 연결을 생성합니다."""
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    """실습에 필요한 사용자와 지원서 데이터를 초기화합니다."""
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY,
                reference TEXT UNIQUE NOT NULL,
                owner_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                intro TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'review',
                created_at TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(owner_id) REFERENCES users(id)
            );
            """
        )

        # 지원자(guest)와 운영진(admin) 계정을 등록합니다.
        db.execute(
            "INSERT OR IGNORE INTO users VALUES (?, ?, ?, ?)",
            (1, "admin", generate_password_hash("admin-not-for-players"), "admin"),
        )
        db.execute(
            "INSERT OR IGNORE INTO users VALUES (?, ?, ?, ?)",
            (2, "guest", generate_password_hash("guest"), "applicant"),
        )
        db.execute(
            "UPDATE users SET password_hash = ? WHERE id = 2",
            (generate_password_hash("guest"),),
        )

        # 운영진 화면이 비어 보이지 않도록 예시 지원서를 하나 넣어 둡니다.
        db.execute(
            """INSERT OR IGNORE INTO applications
               (id, reference, owner_id, name, intro, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'review', ?)""",
            (
                1,
                "2027-013",
                2,
                "김예시",
                "보안 동아리에서 웹 해킹을 배우고 싶어 지원합니다. 꾸준히 공부하겠습니다.",
                "2027년 1월 2일 오후 2:14",
            ),
        )


# ---------------------------------------------------------------------------
# v1.0 "보안 필터": 소문자 <script> 여는·닫는 태그 문자열만 한 번 지웁니다.
#   - 이벤트 핸들러 속성(onerror, onload ...)이나 대소문자 변형은 걸러지지 않습니다.
#   - 안전한 방어는 출력 시 HTML 인코딩(escape)이지만, 이 서버는 필터만 적용합니다.
# ---------------------------------------------------------------------------
def weak_filter(value):
    return re.sub(r"<\/?script>", "", value)


def render_intro(intro):
    """취약점: 자기소개를 필터만 거친 뒤 그대로 HTML로 출력합니다."""
    return weak_filter(intro)


def request_admin_review(review_url):
    """제출된 지원서를 운영진 봇의 검토 대기열에 전달합니다."""
    try:
        response = requests.post(f"{BOT_URL}/visit", json={"url": review_url}, timeout=15)
        response.raise_for_status()
    except requests.RequestException as error:
        raise RuntimeError("운영진 검토 서비스를 사용할 수 없습니다.") from error


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    with get_db() as db:
        return db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        with get_db() as db:
            user = db.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            response = redirect(url_for("apply"))
            # 지원자 브라우저에서 읽을 수 있는 세션 표시 쿠키(비 HttpOnly).
            # FLAG는 들어 있지 않습니다.
            response.set_cookie(
                "sid",
                f"guest-{secrets.token_hex(3)}",
                httponly=False,
                samesite="Lax",
            )
            return response
        return render_template("login.html", error="아이디 또는 비밀번호가 올바르지 않습니다."), 401
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/bot-login")
def bot_login():
    """운영진 봇만 사용하는 내부 로그인 경로입니다."""
    if not secrets.compare_digest(request.args.get("token", ""), ADMIN_BOT_TOKEN):
        return "Forbidden", 403
    session.clear()
    session["user_id"] = 1
    response = redirect(url_for("apply"))
    # 취약점의 핵심: 운영진 쿠키에 FLAG가 들어 있고, HttpOnly가 아니라
    # 페이지의 JavaScript(document.cookie)에서 읽을 수 있습니다.
    response.set_cookie("sid", f"admin-{secrets.token_hex(3)}", httponly=False, samesite="Lax")
    response.set_cookie("flag", FLAG, httponly=False, samesite="Lax")
    return response


@app.get("/")
@login_required
def index():
    return redirect(url_for("apply"))


@app.route("/apply", methods=["GET", "POST"])
@login_required
def apply():
    user = current_user()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        intro = request.form.get("intro", "").strip()
        if not name or not intro:
            return render_template(
                "apply.html",
                user=user,
                applications=_my_applications(user),
                error="이름과 자기소개를 모두 입력해 주세요.",
            ), 400
        if len(intro) > MAX_INTRO_LENGTH:
            return render_template(
                "apply.html",
                user=user,
                applications=_my_applications(user),
                error="자기소개가 너무 깁니다.",
            ), 400

        now = datetime.now(ZoneInfo("Asia/Seoul"))
        with get_db() as db:
            last = db.execute(
                "SELECT MAX(CAST(substr(reference, 6) AS INTEGER)) FROM applications"
            ).fetchone()[0] or 13
            reference = f"2027-{last + 1:03d}"
            db.execute(
                """INSERT INTO applications
                   (reference, owner_id, name, intro, status, created_at)
                   VALUES (?, ?, ?, ?, 'review', ?)""",
                (
                    reference,
                    user["id"],
                    name,
                    intro,
                    f"{now.year}년 {now.month}월 {now.day}일 "
                    f"{'오전' if now.hour < 12 else '오후'} "
                    f"{(now.hour - 1) % 12 + 1}:{now.minute:02d}",
                ),
            )

        # 제출과 동시에 운영진 봇에게 검토 페이지 방문을 요청합니다.
        # 봇은 도커 내부에서 접속하므로 게이트웨이 주소를 사용합니다.
        review_url = REVIEW_BASE.rstrip("/") + url_for(
            "admin_review", reference=reference
        )
        error = None
        try:
            request_admin_review(review_url)
        except RuntimeError as exc:
            error = str(exc)
        return render_template(
            "apply.html",
            user=user,
            applications=_my_applications(user),
            submitted=reference,
            error=error,
        )

    return render_template("apply.html", user=user, applications=_my_applications(user))


def _my_applications(user):
    with get_db() as db:
        rows = db.execute(
            """SELECT reference, name, status, created_at
               FROM applications WHERE owner_id = ?
               ORDER BY id DESC""",
            (user["id"],),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/admin/review/<reference>")
@login_required
def admin_review(reference):
    """운영진 검토 화면.

    역할을 따로 검사하지 않으므로 지원자(guest)가 직접 열어 "미리보기"로
    쓸 수 있고, 운영진 봇은 admin 세션으로 같은 페이지를 엽니다. 자기소개는
    weak_filter만 거친 뒤 그대로 출력되므로 저장형 XSS가 실행됩니다.
    """
    with get_db() as db:
        application = db.execute(
            "SELECT * FROM applications WHERE reference = ?", (reference,)
        ).fetchone()
    if not application:
        return "지원서를 찾을 수 없습니다.", 404
    return render_template(
        "review.html",
        reference=application["reference"],
        name=render_intro(application["name"]),
        intro=render_intro(application["intro"]),
        created_at=application["created_at"],
    )


init_db()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
