
import os
import re
import json
import secrets
import sqlite3

import requests

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, jsonify,
    Response, stream_with_context
)

from flask_wtf.csrf import CSRFProtect
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)
from functools import wraps

from database import create_tables, get_db_connection


# ---------------- FLASK CONFIGURATION ----------------

app = Flask(__name__)

app.config["SECRET_KEY"] = (
    os.environ.get("MINIGEMINI_SECRET_KEY")
    or secrets.token_hex(32)
)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["WTF_CSRF_TIME_LIMIT"] = None

csrf = CSRFProtect(app)


# ---------------- AI PROVIDER SETTINGS ----------------

# Local AI: Ollama + Qwen
OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "qwen2.5:1.5b"

# Provider selection
AI_PROVIDER = os.environ.get(
    "AI_PROVIDER", "ollama"
).lower()

# Online AI: Gemini
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

GEMINI_MODEL = os.environ.get(
    "GEMINI_MODEL", "gemini-2.5-flash"
)

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/"
    f"models/{GEMINI_MODEL}:streamGenerateContent?alt=sse"
)


# ---------------- SYSTEM PROMPT ----------------

SYSTEM_PROMPT = """
You are MiniGemini, an intelligent and reliable AI assistant.

GENERAL RULES:
- Give accurate and complete answers.
- Use simple, clear English.
- Organize answers with headings and bullet points.
- Understand follow-up messages using conversation history.
- Never invent facts.

PROGRAMMING RULES:
- Provide correct, runnable code.
- Explain code step by step.
- Include examples when appropriate.

STUDENT SUPPORT:
- Explain difficult concepts simply.
- Help with programming, mathematics and engineering.
"""


# ---------------- DATABASE ----------------

create_tables()


# ---------------- LOGIN REQUIRED ----------------

def login_required(view):

    @wraps(view)
    def wrapped(*args, **kwargs):

        if "user_id" not in session:

            if request.path.startswith("/api/"):
                return jsonify({
                    "error": "Please log in again."
                }), 401

            return redirect(url_for("login"))

        return view(*args, **kwargs)

    return wrapped


# ---------------- CURRENT USER ----------------

def current_user():

    if "user_id" not in session:
        return None

    with get_db_connection() as conn:

        return conn.execute(
            """
            SELECT id, username, email
            FROM users
            WHERE id = ?
            """,
            (session["user_id"],)
        ).fetchone()


# ---------------- SECURITY HEADERS ----------------

@app.after_request
def security_headers(response):

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"

    response.headers["Referrer-Policy"] = (
        "strict-origin-when-cross-origin"
    )

    return response


# ---------------- HOME ----------------

@app.route("/")
def home():

    if "user_id" not in session:
        return redirect(url_for("login"))

    user = current_user()

    if user is None:
        session.clear()
        return redirect(url_for("login"))

    return render_template("index.html", user=user)


# ---------------- SIGNUP ----------------

@app.route("/signup", methods=["GET", "POST"])
def signup():

    if "user_id" in session:
        return redirect(url_for("home"))

    if request.method == "POST":

        username = request.form.get(
            "username", ""
        ).strip()

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get("password", "")

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if not re.fullmatch(
            r"[A-Za-z0-9_]{3,24}", username
        ):

            flash(
                "Username must be 3–24 characters using letters, numbers or underscores.",
                "error"
            )

        elif (
            len(email) > 254
            or not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+", email
            )
        ):

            flash("Enter a valid email address.", "error")

        elif len(password) < 8:

            flash(
                "Password must contain at least 8 characters.",
                "error"
            )

        elif password != confirm_password:

            flash("Passwords do not match.", "error")

        else:

            password_hash = generate_password_hash(password)

            try:

                with get_db_connection() as conn:

                    cursor = conn.execute(
                        """
                        INSERT INTO users
                        (username, email, password_hash)
                        VALUES (?, ?, ?)
                        """,
                        (username, email, password_hash)
                    )

                    user_id = cursor.lastrowid
                    conn.commit()

                session.clear()

                session["user_id"] = user_id
                session["username"] = username
                session.permanent = True

                return redirect(url_for("home"))

            except sqlite3.IntegrityError:

                flash(
                    "That username or email is already registered.",
                    "error"
                )

    return render_template("signup.html")


# ---------------- LOGIN ----------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if "user_id" in session:
        return redirect(url_for("home"))

    if request.method == "POST":

        identity = request.form.get(
            "identity", ""
        ).strip()

        password = request.form.get("password", "")

        with get_db_connection() as conn:

            user = conn.execute(
                """
                SELECT id, username, email, password_hash
                FROM users
                WHERE username = ? OR email = ?
                """,
                (identity, identity.lower())
            ).fetchone()

        if user and check_password_hash(
            user["password_hash"], password
        ):

            session.clear()

            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session.permanent = True

            return redirect(url_for("home"))

        flash(
            "Incorrect username/email or password.",
            "error"
        )

    return render_template("login.html")


# ---------------- LOGOUT ----------------

@app.route("/logout", methods=["POST"])
@login_required
def logout():

    session.clear()

    flash("You have been logged out.", "success")

    return redirect(url_for("login"))


# ---------------- LIST CHATS ----------------

@app.get("/api/chats")
@login_required
def list_chats():

    with get_db_connection() as conn:

        rows = conn.execute(
            """
            SELECT id, title, updated_at
            FROM conversations
            WHERE user_id = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (session["user_id"],)
        ).fetchall()

    return jsonify([dict(row) for row in rows])


# ---------------- CREATE CHAT ----------------

@app.post("/api/chats")
@login_required
def create_chat():

    with get_db_connection() as conn:

        cursor = conn.execute(
            """
            INSERT INTO conversations (user_id, title)
            VALUES (?, ?)
            """,
            (session["user_id"], "New Chat")
        )

        conn.commit()

        chat_id = cursor.lastrowid

    return jsonify({
        "id": chat_id,
        "title": "New Chat"
    }), 201


# ---------------- OPEN CHAT ----------------

@app.get("/api/chats/<int:chat_id>")
@login_required
def get_chat(chat_id):

    with get_db_connection() as conn:

        chat = conn.execute(
            """
            SELECT id, title
            FROM conversations
            WHERE id = ? AND user_id = ?
            """,
            (chat_id, session["user_id"])
        ).fetchone()

        if chat is None:

            return jsonify({
                "error": "Conversation not found."
            }), 404

        messages = conn.execute(
            """
            SELECT role, content, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id ASC
            """,
            (chat_id,)
        ).fetchall()

    return jsonify({
        "id": chat["id"],
        "title": chat["title"],
        "messages": [dict(row) for row in messages]
    })


# ---------------- RENAME CHAT ----------------

@app.patch("/api/chats/<int:chat_id>")
@login_required
def rename_chat(chat_id):

    data = request.get_json(silent=True) or {}

    title = data.get("title", "")

    if not isinstance(title, str) or not title.strip():

        return jsonify({
            "error": "Enter a chat title."
        }), 400

    title = title.strip()[:80]

    with get_db_connection() as conn:

        cursor = conn.execute(
            """
            UPDATE conversations
            SET title = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (title, chat_id, session["user_id"])
        )

        conn.commit()

    if cursor.rowcount == 0:

        return jsonify({
            "error": "Conversation not found."
        }), 404

    return jsonify({
        "success": True,
        "title": title
    })


# ---------------- DELETE CHAT ----------------

@app.delete("/api/chats/<int:chat_id>")
@login_required
def delete_chat(chat_id):

    with get_db_connection() as conn:

        cursor = conn.execute(
            """
            DELETE FROM conversations
            WHERE id = ? AND user_id = ?
            """,
            (chat_id, session["user_id"])
        )

        conn.commit()

    if cursor.rowcount == 0:

        return jsonify({
            "error": "Conversation not found."
        }), 404

    return jsonify({"success": True})


# ---------------- AI CHAT ----------------

@app.post("/api/chat")
@login_required
def chat():

    data = request.get_json(silent=True) or {}

    message = data.get("message", "")
    chat_id = data.get("chat_id")

    if not isinstance(message, str) or not message.strip():

        return jsonify({
            "error": "Please enter a message."
        }), 400

    message = message.strip()

    if len(message) > 4000:

        return jsonify({
            "error": "Message is too long."
        }), 400

    # -------- DATABASE AND CHAT HISTORY --------

    with get_db_connection() as conn:

        if chat_id is None:

            cursor = conn.execute(
                """
                INSERT INTO conversations (user_id, title)
                VALUES (?, ?)
                """,
                (
                    session["user_id"],
                    message[:45] + (
                        "..." if len(message) > 45 else ""
                    )
                )
            )

            chat_id = cursor.lastrowid

        else:

            try:
                chat_id = int(chat_id)
            except (TypeError, ValueError):

                return jsonify({
                    "error": "Invalid conversation."
                }), 400

            owned = conn.execute(
                """
                SELECT id FROM conversations
                WHERE id = ? AND user_id = ?
                """,
                (chat_id, session["user_id"])
            ).fetchone()

            if owned is None:

                return jsonify({
                    "error": "Conversation not found."
                }), 404

        previous = conn.execute(
            """
            SELECT role, content
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id DESC
            LIMIT 20
            """,
            (chat_id,)
        ).fetchall()

        previous = list(reversed(previous))

        conn.execute(
            """
            INSERT INTO messages
            (conversation_id, role, content)
            VALUES (?, 'user', ?)
            """,
            (chat_id, message)
        )

        conn.execute(
            """
            UPDATE conversations
            SET updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (chat_id,)
        )

        conn.commit()

    # -------- PREPARE AI MESSAGES --------

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT
        }
    ]

    messages.extend(
        {
            "role": row["role"],
            "content": row["content"][:4000]
        }
        for row in previous
    )

    messages.append({
        "role": "user",
        "content": message
    })

    # -------- STREAM AI RESPONSE --------

    def generate():

        assistant_text = ""

        try:

            # ==================================
            # GEMINI ONLINE MODE
            # ==================================

            if AI_PROVIDER == "gemini":

                if not GEMINI_API_KEY:

                    yield json.dumps({
                        "error": "Gemini API key is not configured."
                    }) + "\n"

                    return

                gemini_contents = []

                for item in messages:

                    if item["role"] == "system":
                        continue

                    role = (
                        "model"
                        if item["role"] == "assistant"
                        else "user"
                    )

                    gemini_contents.append({
                        "role": role,
                        "parts": [{
                            "text": item["content"]
                        }]
                    })

                payload = {
                    "systemInstruction": {
                        "parts": [{
                            "text": SYSTEM_PROMPT
                        }]
                    },
                    "contents": gemini_contents,
                    "generationConfig": {
                        "temperature": 0.5,
                        "maxOutputTokens": 800
                    }
                }

                with requests.post(
                    GEMINI_URL,
                    headers={
                        "x-goog-api-key": GEMINI_API_KEY,
                        "Content-Type": "application/json"
                    },
                    json=payload,
                    stream=True,
                    timeout=(15, 180)
                ) as response:

                    response.raise_for_status()

                    for line in response.iter_lines():

                        if not line:
                            continue

                        if isinstance(line, bytes):
                            line = line.decode("utf-8")

                        if not line.startswith("data:"):
                            continue

                        raw_data = line[5:].strip()

                        if not raw_data:
                            continue

                        item = json.loads(raw_data)

                        candidates = item.get(
                            "candidates", []
                        )

                        if not candidates:
                            continue

                        parts = (
                            candidates[0]
                            .get("content", {})
                            .get("parts", [])
                        )

                        for part in parts:

                            token = part.get("text", "")

                            if token:

                                assistant_text += token

                                yield json.dumps({
                                    "token": token
                                }) + "\n"

            # ==================================
            # LOCAL OLLAMA MODE
            # ==================================

            elif AI_PROVIDER == "ollama":

                with requests.post(
                    OLLAMA_URL,
                    json={
                        "model": DEFAULT_MODEL,
                        "messages": messages,
                        "stream": True,
                        "keep_alive": "5m",
                        "options": {
                            "temperature": 0.5,
                            "num_ctx": 2048,
                            "num_predict": 800
                        }
                    },
                    stream=True,
                    timeout=(10, 180)
                ) as response:

                    response.raise_for_status()

                    for line in response.iter_lines():

                        if not line:
                            continue

                        item = json.loads(line)

                        token = item.get(
                            "message", {}
                        ).get("content", "")

                        if token:

                            assistant_text += token

                            yield json.dumps({
                                "token": token
                            }) + "\n"

                        if item.get("done"):
                            break

            # ==================================
            # INVALID PROVIDER
            # ==================================

            else:

                yield json.dumps({
                    "error": "Invalid AI provider configuration."
                }) + "\n"

                return

            # ==================================
            # SAVE ASSISTANT RESPONSE
            # ==================================

            if assistant_text:

                with get_db_connection() as conn:

                    conn.execute(
                        """
                        INSERT INTO messages
                        (conversation_id, role, content)
                        VALUES (?, 'assistant', ?)
                        """,
                        (chat_id, assistant_text)
                    )

                    conn.execute(
                        """
                        UPDATE conversations
                        SET updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (chat_id,)
                    )

                    conn.commit()

            yield json.dumps({
                "done": True,
                "chat_id": chat_id
            }) + "\n"

        # -------- ERROR HANDLING --------

        except requests.exceptions.ConnectionError:

            if AI_PROVIDER == "gemini":

                error_message = (
                    "Could not connect to Gemini. "
                    "Check your internet connection."
                )

            else:

                error_message = (
                    "Ollama is not running. "
                    "Start Ollama and try again."
                )

            yield json.dumps({
                "error": error_message
            }) + "\n"

        except requests.exceptions.Timeout:

            yield json.dumps({
                "error": "The AI service took too long to respond."
            }) + "\n"

        except requests.exceptions.HTTPError as e:

            status_code = (
                e.response.status_code
                if e.response is not None else "Unknown"
            )

            error_details = (
                e.response.text[:2000]
                if e.response is not None else str(e)
            )

            app.logger.error(
                "AI PROVIDER HTTP ERROR | Status: %s | Details: %s",
                status_code,
                error_details
            )

            yield json.dumps({
                "error": f"AI service error (HTTP {status_code}). Check Render logs."
            }) + "\n"

        except Exception:

            app.logger.exception("Chat streaming error")

            yield json.dumps({
                "error": "Something went wrong."
            }) + "\n"

    return Response(
        stream_with_context(generate()),
        content_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )


# ---------------- RUN APPLICATION ----------------

if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
        threaded=True
    )
