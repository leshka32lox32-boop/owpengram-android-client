from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite
import phonenumbers
import pycountry
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("KRUTOGRAM_DB_PATH", str(ROOT / "data" / "krutogram.db")))
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
PASSWORD_ITERATIONS = 250_000
RANDOM_SUFFIX_DIGITS = 10
AUTH_ATTEMPT_WINDOW_SECONDS = 15 * 60
AUTH_MAX_ATTEMPTS = 8
AUTH_BLOCK_SECONDS = 15 * 60
bearer = HTTPBearer(auto_error=False)


def _country_catalogue() -> list[dict[str, str]]:
    countries: list[dict[str, str]] = []
    for calling_code, regions in phonenumbers.COUNTRY_CODE_TO_REGION_CODE.items():
        for region in regions:
            if region == "001":
                continue
            country = pycountry.countries.get(alpha_2=region)
            countries.append({
                "iso2": region,
                "name": country.name if country is not None else region,
                "calling_code": f"+{calling_code}",
            })
    countries.sort(key=lambda item: (item["name"].casefold(), item["iso2"]))
    return countries


COUNTRIES = _country_catalogue()
VALID_CALLING_CODES = {item["calling_code"] for item in COUNTRIES}


class RegisterRequest(BaseModel):
    country_calling_code: str = Field(min_length=2, max_length=4)
    code: str = Field(min_length=8, max_length=8)
    password: str = Field(min_length=8, max_length=128)
    device_label: str | None = Field(default=None, max_length=80)


class LoginRequest(BaseModel):
    account_number: str = Field(min_length=12, max_length=14)
    password: str = Field(min_length=1, max_length=128)
    device_label: str | None = Field(default=None, max_length=80)


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return f"{salt.hex()}:{digest.hex()}"


def _verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        salt_hex, digest_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return hmac.compare_digest(actual, expected)


def _validate_calling_code(value: str) -> str:
    code = value.strip()
    if code not in VALID_CALLING_CODES:
        raise HTTPException(status_code=422, detail="Выбери действующий международный код страны.")
    return code


def _generate_account_number(calling_code: str) -> str:
    suffix = f"{secrets.randbelow(10 ** RANDOM_SUFFIX_DIGITS):0{RANDOM_SUFFIX_DIGITS}d}"
    return calling_code + suffix


def _iso_now(timestamp: int | None = None) -> str:
    value = timestamp if timestamp is not None else int(time.time())
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


async def _ensure_schema() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL DEFAULT '',
                coins INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_daily TEXT,
                kruto_number TEXT,
                number_kind TEXT NOT NULL DEFAULT 'normal'
            )
        """)
        cur = await con.execute("PRAGMA table_info(users)")
        columns = {row[1] for row in await cur.fetchall()}
        migrations = {
            "account_number": "ALTER TABLE users ADD COLUMN account_number TEXT",
            "country_calling_code": "ALTER TABLE users ADD COLUMN country_calling_code TEXT",
            "app_password_hash": "ALTER TABLE users ADD COLUMN app_password_hash TEXT",
        }
        for column, sql in migrations.items():
            if column not in columns:
                await con.execute(sql)

        await con.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_account_number
            ON users(account_number)
            WHERE account_number IS NOT NULL AND account_number <> ''
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS app_link_codes (
                code TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                used INTEGER NOT NULL DEFAULT 0
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_app_link_codes_user
            ON app_link_codes(user_id, expires_at)
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS auth_attempts (
                attempt_key TEXT PRIMARY KEY,
                window_started_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                blocked_until INTEGER
            )
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS app_sessions (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                revoked_at INTEGER,
                device_label TEXT NOT NULL DEFAULT ''
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_app_sessions_user
            ON app_sessions(user_id, expires_at)
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                chat_type TEXT NOT NULL DEFAULT 'private',
                title TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS chat_members (
                chat_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                joined_at INTEGER NOT NULL,
                last_read_at INTEGER,
                PRIMARY KEY(chat_id, user_id)
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_chat_members_user
            ON chat_members(user_id, joined_at)
        """)
        cur = await con.execute("PRAGMA table_info(chat_members)")
        member_columns = {row[1] for row in await cur.fetchall()}
        if "role" not in member_columns:
            await con.execute("ALTER TABLE chat_members ADD COLUMN role TEXT NOT NULL DEFAULT 'member'")
        await con.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL,
                sender_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                edited_at INTEGER,
                deleted_at INTEGER
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_chat_time
            ON messages(chat_id, created_at DESC)
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS attachments (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, uploader_id INTEGER NOT NULL,
                original_name TEXT NOT NULL, media_type TEXT NOT NULL, size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL, storage_name TEXT NOT NULL, created_at INTEGER NOT NULL
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_attachments_chat_time
            ON attachments(chat_id, created_at DESC)
        """)
        cur = await con.execute("PRAGMA table_info(messages)")
        message_columns = {row[1] for row in await cur.fetchall()}
        if "forwarded_from_id" not in message_columns:
            await con.execute("ALTER TABLE messages ADD COLUMN forwarded_from_id TEXT")
        if "attachment_id" not in message_columns:
            await con.execute("ALTER TABLE messages ADD COLUMN attachment_id TEXT")

        if "gift_instance_id" not in message_columns:
            await con.execute("ALTER TABLE messages ADD COLUMN gift_instance_id TEXT")
        await con.execute("""
            CREATE TABLE IF NOT EXISTS star_wallets (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0),
                updated_at INTEGER NOT NULL
            )
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS star_ledger (
                entry_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                delta INTEGER NOT NULL, reason TEXT NOT NULL,
                reference_id TEXT, created_at INTEGER NOT NULL
            )
        """)
        await con.execute("CREATE INDEX IF NOT EXISTS idx_star_ledger_user_time ON star_ledger(user_id, created_at DESC)")
        await con.execute("""
            CREATE TABLE IF NOT EXISTS gift_catalog (
                gift_id TEXT PRIMARY KEY, name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', emoji TEXT NOT NULL DEFAULT '🎁',
                stars_price INTEGER NOT NULL CHECK(stars_price >= 0),
                rarity TEXT NOT NULL DEFAULT 'common', collectible INTEGER NOT NULL DEFAULT 1,
                transferable INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1
            )
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS gift_instances (
                instance_id TEXT PRIMARY KEY, gift_id TEXT NOT NULL,
                owner_id INTEGER NOT NULL, from_user_id INTEGER NOT NULL,
                chat_id TEXT, message_id TEXT, created_at INTEGER NOT NULL
            )
        """)
        await con.execute("CREATE INDEX IF NOT EXISTS idx_gift_instances_owner ON gift_instances(owner_id, created_at DESC)")
        await con.execute("""
            CREATE TABLE IF NOT EXISTS gift_transfer_events (
                event_id TEXT PRIMARY KEY, instance_id TEXT NOT NULL,
                from_user_id INTEGER NOT NULL, to_user_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)
        gift_seeds = [
            ("paper_crane", "Бумажный журавлик", "Небольшой знак внимания", "🕊️", 25, "common", 1, 1, 1),
            ("neon_fox", "Неоновая лиса", "Коллекционный светящийся сувенир", "🦊", 75, "rare", 1, 1, 1),
            ("crystal_flower", "Кристальный цветок", "Редкий коллекционный подарок", "💎", 150, "epic", 1, 1, 1),
            ("orbit_cat", "Кот на орбите", "Космический коллекционный предмет", "🐈", 300, "epic", 1, 1, 1),
            ("golden_comet", "Золотая комета", "Легендарный коллекционный подарок", "☄️", 500, "legendary", 1, 1, 1),
        ]
        await con.executemany("""
            INSERT OR IGNORE INTO gift_catalog
            (gift_id, name, description, emoji, stars_price, rarity, collectible, transferable, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, gift_seeds)
        # One-time welcome Stars grant for existing accounts. Demo currency only:
        # it has no cash value and cannot be purchased or withdrawn.
        cur = await con.execute("SELECT user_id FROM users")
        for (existing_user_id,) in await cur.fetchall():
            wallet = await con.execute("""
                INSERT OR IGNORE INTO star_wallets(user_id, balance, updated_at)
                VALUES (?, 500, ?)
            """, (int(existing_user_id), int(time.time())))
            if wallet.rowcount == 1:
                await con.execute("""
                    INSERT INTO star_ledger(entry_id, user_id, delta, reason, reference_id, created_at)
                    VALUES (?, ?, 500, 'welcome_bonus', NULL, ?)
                """, (uuid.uuid4().hex, int(existing_user_id), int(time.time())))
        await con.execute("""
            CREATE TABLE IF NOT EXISTS message_reactions (
                message_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                reaction TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY(message_id, user_id, reaction)
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_reactions_message
            ON message_reactions(message_id)
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS message_receipts (
                message_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                delivered_at INTEGER,
                read_at INTEGER,
                PRIMARY KEY(message_id, user_id)
            )
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS wallet_balances (
                user_id INTEGER NOT NULL,
                currency TEXT NOT NULL,
                balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0),
                PRIMARY KEY(user_id, currency)
            )
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS wallet_ledger (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                currency TEXT NOT NULL,
                amount INTEGER NOT NULL,
                entry_type TEXT NOT NULL,
                reference_id TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_wallet_ledger_user
            ON wallet_ledger(user_id, created_at DESC)
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS gifts (
                id TEXT PRIMARY KEY,
                sender_id INTEGER NOT NULL,
                recipient_id INTEGER NOT NULL,
                gift_type TEXT NOT NULL,
                stars_price INTEGER NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_gifts_recipient
            ON gifts(recipient_id, created_at DESC)
        """)
        await con.execute("""
            CREATE TABLE IF NOT EXISTS nfts (
                id TEXT PRIMARY KEY,
                owner_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                rarity TEXT NOT NULL DEFAULT 'common',
                minted_at INTEGER NOT NULL,
                transferred_at INTEGER
            )
        """)
        await con.execute("""
            CREATE INDEX IF NOT EXISTS idx_nfts_owner
            ON nfts(owner_id, minted_at DESC)
        """)
        await con.commit()


def _auth_attempt_key(scope: str, value: str) -> str:
    normalized = f"{scope}:{value.strip().casefold()}".encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


async def _consume_auth_attempt(
    con: aiosqlite.Connection, attempt_key: str, now: int | None = None
) -> None:
    current = now if now is not None else int(time.time())
    cur = await con.execute(
        "SELECT window_started_at, attempts, blocked_until FROM auth_attempts WHERE attempt_key=?",
        (attempt_key,),
    )
    row = await cur.fetchone()
    if row is not None and row[2] is not None and int(row[2]) > current:
        raise HTTPException(status_code=429, detail="Слишком много попыток. Повтори позже.")
    if row is None or current - int(row[0]) >= AUTH_ATTEMPT_WINDOW_SECONDS:
        await con.execute(
            "INSERT OR REPLACE INTO auth_attempts(attempt_key, window_started_at, attempts, blocked_until) VALUES (?, ?, 1, NULL)",
            (attempt_key, current),
        )
        return
    attempts = int(row[1]) + 1
    blocked_until = current + AUTH_BLOCK_SECONDS if attempts > AUTH_MAX_ATTEMPTS else None
    await con.execute(
        "UPDATE auth_attempts SET attempts=?, blocked_until=? WHERE attempt_key=?",
        (attempts, blocked_until, attempt_key),
    )
    if blocked_until is not None:
        # Persist the lockout before returning the rate-limit response.
        await con.commit()
        raise HTTPException(status_code=429, detail="Слишком много попыток. Повтори позже.")


async def _clear_auth_attempt(
    con: aiosqlite.Connection, attempt_key: str
) -> None:
    await con.execute("DELETE FROM auth_attempts WHERE attempt_key=?", (attempt_key,))


async def _create_session_async(
    con: aiosqlite.Connection, user_id: int, device_label: str | None
) -> tuple[str, str, str]:
    token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    session_id = uuid.uuid4().hex
    now = int(time.time())
    expires = now + SESSION_TTL_SECONDS
    await con.execute("""
        INSERT INTO app_sessions(id, user_id, token_hash, created_at, expires_at, device_label)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (session_id, user_id, token_hash, now, expires, (device_label or "")[:80]))
    return token, session_id, _iso_now(expires)


async def _account_payload(con: aiosqlite.Connection, user_id: int) -> dict[str, Any]:
    cur = await con.execute("""
        SELECT account_number, country_calling_code, display_name
        FROM users WHERE user_id=?
    """, (user_id,))
    row = await cur.fetchone()
    if row is None or not row[0]:
        raise HTTPException(status_code=404, detail="Аккаунт не найден.")
    return {
        "account_number": row[0],
        "country_calling_code": row[1] or "",
        "display_name": row[2] or "",
        "premium": True,
    }


async def _current_session(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> dict[str, Any]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Требуется авторизация.")
    token_hash = hashlib.sha256(credentials.credentials.encode("utf-8")).hexdigest()
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT id, user_id, expires_at, revoked_at
            FROM app_sessions WHERE token_hash=?
        """, (token_hash,))
        row = await cur.fetchone()
    if row is None or row[3] is not None or row[2] <= int(time.time()):
        raise HTTPException(status_code=401, detail="Сессия недействительна или истекла.")
    return {"session_id": row[0], "user_id": row[1]}



app = FastAPI(title="Krutogram API", version="1.0.0")


class ChatSocketHub:
    """In-process WebSocket fanout; use a shared broker for multi-worker deployments."""

    def __init__(self) -> None:
        self.connections: dict[str, dict[WebSocket, int]] = {}

    async def connect(self, chat_id: str, websocket: WebSocket, user_id: int) -> None:
        await websocket.accept()
        self.connections.setdefault(chat_id, {})[websocket] = user_id

    def disconnect(self, chat_id: str, websocket: WebSocket) -> None:
        peers = self.connections.get(chat_id)
        if peers is not None:
            peers.pop(websocket, None)
            if not peers:
                self.connections.pop(chat_id, None)

    async def publish(self, chat_id: str, event: dict[str, Any]) -> None:
        peers = dict(self.connections.get(chat_id, {}))
        if not peers:
            return
        async with aiosqlite.connect(DB_PATH) as con:
            cur = await con.execute(
                "SELECT user_id FROM chat_members WHERE chat_id=?",
                (chat_id,),
            )
            current_members = {int(row[0]) for row in await cur.fetchall()}
        for peer, user_id in peers.items():
            if user_id not in current_members:
                self.disconnect(chat_id, peer)
                try:
                    await peer.close(code=4404)
                except Exception:
                    pass
                continue
            try:
                await peer.send_json(event)
            except Exception:
                self.disconnect(chat_id, peer)


chat_socket_hub = ChatSocketHub()


async def _websocket_session(websocket: WebSocket) -> dict[str, Any] | None:
    token = websocket.query_params.get("token", "")
    if not token or len(token) > 512:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT id, user_id, expires_at, revoked_at
            FROM app_sessions WHERE token_hash=?
        """, (token_hash,))
        row = await cur.fetchone()
    if row is None or row[3] is not None or row[2] <= int(time.time()):
        return None
    return {"session_id": row[0], "user_id": int(row[1])}


@app.websocket("/ws/chats/{chat_id}")
async def chat_websocket(websocket: WebSocket, chat_id: str) -> None:
    if not chat_id or len(chat_id) > 64:
        await websocket.close(code=4404)
        return
    session = await _websocket_session(websocket)
    if session is None:
        await websocket.close(code=4401)
        return
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute(
            "SELECT 1 FROM chat_members WHERE chat_id=? AND user_id=?",
            (chat_id, session["user_id"]),
        )
        if await cur.fetchone() is None:
            await websocket.close(code=4404)
            return
    await chat_socket_hub.connect(chat_id, websocket, int(session['user_id']))
    try:
        await websocket.send_json({"type": "connected", "chat_id": chat_id})
        while True:
            # Client pings keep the connection alive; server events are pushed independently.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        chat_socket_hub.disconnect(chat_id, websocket)


@app.on_event("startup")
async def startup() -> None:
    await _ensure_schema()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "krutogram"}


@app.get("/meta/countries")
async def countries() -> dict[str, Any]:
    return {"success": True, "countries": COUNTRIES}


@app.post("/auth/register")
async def register(data: RegisterRequest, request: Request) -> dict[str, Any]:
    client_ip = request.client.host if request.client is not None else "unknown"
    attempt_key = _auth_attempt_key("register", client_ip)
    # Commit the attempt counter independently so invalid/expired codes cannot
    # roll back the throttle when the registration transaction is rejected.
    async with aiosqlite.connect(DB_PATH) as rate_con:
        await rate_con.execute("BEGIN IMMEDIATE")
        await _consume_auth_attempt(rate_con, attempt_key)
        await rate_con.commit()

    calling_code = _validate_calling_code(data.country_calling_code)
    code = data.code.strip()
    if not code.isdigit() or len(code) != 8:
        raise HTTPException(status_code=422, detail="Код должен состоять из 8 цифр.")

    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        cur = await con.execute("""
            SELECT user_id, expires_at, used
            FROM app_link_codes WHERE code=?
        """, (code,))
        link = await cur.fetchone()
        now = int(time.time())
        if link is None or link[1] < now or link[2]:
            await con.rollback()
            raise HTTPException(status_code=400, detail="Код неверный, истёк или уже использован.")
        user_id = int(link[0])

        cur = await con.execute("""
            SELECT app_password_hash, account_number
            FROM users WHERE user_id=?
        """, (user_id,))
        user = await cur.fetchone()
        if user is None:
            await con.rollback()
            raise HTTPException(status_code=404, detail="Сначала запусти Telegram-бота командой /start.")

        old_password_hash, old_number = user
        if old_number:
            await con.rollback()
            raise HTTPException(status_code=409, detail="Для этого аккаунта номер уже создан.")

        if old_password_hash and not _verify_password(data.password, old_password_hash):
            await con.rollback()
            raise HTTPException(status_code=401, detail="Для переноса старого аккаунта введи прежний пароль.")

        account_number = ""
        for _ in range(12):
            candidate = _generate_account_number(calling_code)
            cur = await con.execute(
                "SELECT 1 FROM users WHERE account_number=?",
                (candidate,)
            )
            if await cur.fetchone() is None:
                account_number = candidate
                break
        if not account_number:
            await con.rollback()
            raise HTTPException(status_code=503, detail="Не удалось выдать номер. Повтори попытку.")

        password_hash = old_password_hash or _hash_password(data.password)
        await con.execute("""
            UPDATE users
            SET account_number=?, country_calling_code=?, app_password_hash=?
            WHERE user_id=?
        """, (account_number, calling_code, password_hash, user_id))
        await con.execute("UPDATE app_link_codes SET used=1 WHERE code=?", (code,))
        wallet = await con.execute("""
            INSERT OR IGNORE INTO star_wallets(user_id, balance, updated_at)
            VALUES (?, 500, ?)
        """, (user_id, int(time.time())))
        if wallet.rowcount == 1:
            await con.execute("""
                INSERT INTO star_ledger(entry_id, user_id, delta, reason, reference_id, created_at)
                VALUES (?, ?, 500, 'welcome_bonus', NULL, ?)
            """, (uuid.uuid4().hex, user_id, int(time.time())))
        await _clear_auth_attempt(con, attempt_key)
        token, session_id, expires_at = await _create_session_async(
            con, user_id, data.device_label
        )
        account = await _account_payload(con, user_id)
        await con.commit()

    return {
        "success": True,
        "message": "Аккаунт создан",
        "account": account,
        "access_token": token,
        "token_type": "Bearer",
        "session_id": session_id,
        "expires_at": expires_at,
    }


@app.post("/auth/login")
async def login(data: LoginRequest, request: Request) -> dict[str, Any]:
    number = data.account_number.strip()
    if not number.startswith("+") or not number[1:].isdigit() or not 11 <= len(number[1:]) <= 13:
        raise HTTPException(status_code=422, detail="Некорректный номер аккаунта.")
    client_ip = request.client.host if request.client is not None else "unknown"
    attempt_key = _auth_attempt_key("login", f"{client_ip}:{number}")

    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        await _consume_auth_attempt(con, attempt_key)
        cur = await con.execute("""
            SELECT user_id, app_password_hash
            FROM users WHERE account_number=?
        """, (number,))
        row = await cur.fetchone()
        if row is None or not _verify_password(data.password, row[1]):
            await con.commit()
            raise HTTPException(status_code=401, detail="Неверный номер аккаунта или пароль.")
        await _clear_auth_attempt(con, attempt_key)
        user_id = int(row[0])
        token, session_id, expires_at = await _create_session_async(
            con, user_id, data.device_label
        )
        account = await _account_payload(con, user_id)
        await con.commit()

    return {
        "success": True,
        "message": "Вход выполнен",
        "account": account,
        "access_token": token,
        "token_type": "Bearer",
        "session_id": session_id,
        "expires_at": expires_at,
    }


@app.get("/auth/me")
async def me(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        account = await _account_payload(con, int(session["user_id"]))
    return {"success": True, "account": account}


@app.post("/auth/logout")
async def logout(session: dict[str, Any] = Depends(_current_session)) -> dict[str, bool]:
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("""
            UPDATE app_sessions SET revoked_at=?
            WHERE id=? AND user_id=? AND revoked_at IS NULL
        """, (int(time.time()), session["session_id"], session["user_id"]))
        await con.commit()
    return {"success": True}


@app.get("/auth/sessions")
async def sessions(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT id, created_at, expires_at, device_label
            FROM app_sessions
            WHERE user_id=? AND revoked_at IS NULL AND expires_at>?
            ORDER BY created_at DESC
        """, (session["user_id"], int(time.time())))
        rows = await cur.fetchall()
    return {
        "success": True,
        "sessions": [{
            "id": row[0],
            "created_at": _iso_now(row[1]),
            "expires_at": _iso_now(row[2]),
            "device_label": row[3],
            "current": row[0] == session["session_id"],
        } for row in rows],
    }


@app.delete("/auth/sessions/{session_id}")
async def revoke_session(
    session_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    if not session_id or len(session_id) > 64:
        raise HTTPException(status_code=422, detail="Некорректный идентификатор сессии.")
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            UPDATE app_sessions SET revoked_at=?
            WHERE id=? AND user_id=? AND revoked_at IS NULL
        """, (int(time.time()), session_id, session["user_id"]))
        await con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="Активная сессия не найдена.")
    return {"success": True}


class CreatePrivateChatRequest(BaseModel):
    peer_account_number: str = Field(min_length=12, max_length=14)


class SendMessageRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4096)

class EditMessageRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4096)


class ForwardMessageRequest(BaseModel):
    target_chat_id: str = Field(min_length=1, max_length=64)


class ReactMessageRequest(BaseModel):
    reaction: str = Field(min_length=1, max_length=16)

class CreateGroupRequest(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    member_account_numbers: list[str] = Field(default_factory=list, max_length=199)


class AddGroupMembersRequest(BaseModel):
    member_account_numbers: list[str] = Field(min_length=1, max_length=199)


class RenameGroupRequest(BaseModel):
    title: str = Field(min_length=1, max_length=128)


async def _require_chat_member(con: aiosqlite.Connection, chat_id: str, user_id: int) -> None:
    cur = await con.execute(
        "SELECT 1 FROM chat_members WHERE chat_id=? AND user_id=?",
        (chat_id, user_id),
    )
    if await cur.fetchone() is None:
        raise HTTPException(status_code=404, detail="Чат не найден.")


@app.post("/chats")
async def create_private_chat(
    data: CreatePrivateChatRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    peer_number = data.peer_account_number.strip()
    if not peer_number.startswith("+") or not peer_number[1:].isdigit() or not 11 <= len(peer_number[1:]) <= 13:
        raise HTTPException(status_code=422, detail="Некорректный номер аккаунта.")
    me_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("SELECT user_id FROM users WHERE account_number=?", (peer_number,))
        peer = await cur.fetchone()
        if peer is None:
            raise HTTPException(status_code=404, detail="Аккаунт не найден.")
        peer_id = int(peer[0])
        if peer_id == me_id:
            raise HTTPException(status_code=400, detail="Нельзя создать личный чат с самим собой.")
        cur = await con.execute("""
            SELECT c.id FROM chats c
            JOIN chat_members a ON a.chat_id=c.id AND a.user_id=?
            JOIN chat_members b ON b.chat_id=c.id AND b.user_id=?
            WHERE c.chat_type='private' LIMIT 1
        """, (me_id, peer_id))
        existing = await cur.fetchone()
        if existing:
            chat_id = existing[0]
        else:
            chat_id = uuid.uuid4().hex
            now = int(time.time())
            await con.execute(
                "INSERT INTO chats(id, chat_type, title, created_at) VALUES (?, 'private', '', ?)",
                (chat_id, now),
            )
            await con.executemany(
                "INSERT INTO chat_members(chat_id, user_id, joined_at) VALUES (?, ?, ?)",
                [(chat_id, me_id, now), (chat_id, peer_id, now)],
            )
            await con.commit()
    return {"success": True, "chat": {"id": chat_id, "type": "private"}}



MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
ATTACHMENT_TYPES = {
    ".jpg": ("image/jpeg", "jpeg"), ".jpeg": ("image/jpeg", "jpeg"),
    ".png": ("image/png", "png"), ".webp": ("image/webp", "webp"),
    ".gif": ("image/gif", "gif"), ".pdf": ("application/pdf", "pdf"),
    ".txt": ("text/plain", "text"), ".csv": ("text/csv", "text"),
}


def _attachment_storage_dir() -> Path:
    return Path(os.environ.get("KRUTOGRAM_MEDIA_DIR", str(DB_PATH.parent / "media")))


def _validate_attachment(data: bytes, filename: str) -> tuple[str, str]:
    if not data:
        raise HTTPException(status_code=422, detail="Файл пустой.")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="Максимальный размер файла — 20 МБ.")
    clean_name = Path(filename.replace("\\", "/")).name.strip()
    suffix = Path(clean_name).suffix.lower()
    definition = ATTACHMENT_TYPES.get(suffix)
    if not clean_name or len(clean_name) > 180 or definition is None:
        raise HTTPException(status_code=415, detail="Поддерживаются JPG, PNG, WebP, GIF, PDF, TXT и CSV.")
    media_type, kind = definition
    valid = False
    if kind == "jpeg":
        valid = data.startswith(b"\xff\xd8\xff")
    elif kind == "png":
        valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif kind == "webp":
        valid = len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    elif kind == "gif":
        valid = data.startswith((b"GIF87a", b"GIF89a"))
    elif kind == "pdf":
        valid = data.startswith(b"%PDF-")
    elif kind == "text":
        try:
            data.decode("utf-8")
            valid = b"\x00" not in data
        except UnicodeDecodeError:
            valid = False
    if not valid:
        raise HTTPException(status_code=415, detail="Содержимое файла не соответствует его расширению.")
    safe_name = "".join(ch for ch in clean_name if ch >= " " and ch not in '\\/:*?"<>|')[:180]
    if not safe_name:
        raise HTTPException(status_code=422, detail="Некорректное имя файла.")
    return safe_name, media_type


@app.post("/chats/{chat_id}/attachments")
async def upload_chat_attachment(
    chat_id: str,
    file: UploadFile = File(...),
    caption: str = Form(default="", max_length=4096),
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, user_id)
    raw = await file.read(MAX_ATTACHMENT_BYTES + 1)
    original_name, media_type = _validate_attachment(raw, file.filename or "file")
    attachment_id = uuid.uuid4().hex
    message_id = uuid.uuid4().hex
    storage_name = f"{attachment_id}{Path(original_name).suffix.lower()}"
    storage_dir = _attachment_storage_dir()
    storage_dir.mkdir(parents=True, exist_ok=True)
    storage_path = storage_dir / storage_name
    storage_path.write_bytes(raw)
    now = int(time.time())
    digest = hashlib.sha256(raw).hexdigest()
    try:
        async with aiosqlite.connect(DB_PATH) as con:
            await _require_chat_member(con, chat_id, user_id)
            await con.execute("""
                INSERT INTO attachments(id, chat_id, uploader_id, original_name, media_type,
                                        size_bytes, sha256, storage_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (attachment_id, chat_id, user_id, original_name, media_type,
                  len(raw), digest, storage_name, now))
            await con.execute("""
                INSERT INTO messages(id, chat_id, sender_id, body, created_at, attachment_id)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (message_id, chat_id, user_id, caption.strip(), now, attachment_id))
            cur = await con.execute(
                "SELECT user_id FROM chat_members WHERE chat_id=? AND user_id<>?",
                (chat_id, user_id),
            )
            recipients = [int(row[0]) for row in await cur.fetchall()]
            await con.executemany(
                "INSERT INTO message_receipts(message_id, user_id) VALUES (?, ?)",
                [(message_id, recipient_id) for recipient_id in recipients],
            )
            await con.commit()
    except Exception:
        storage_path.unlink(missing_ok=True)
        raise
    attachment = {
        "id": attachment_id, "name": original_name, "media_type": media_type,
        "size_bytes": len(raw), "sha256": digest,
        "download_path": f"/chats/{chat_id}/attachments/{attachment_id}",
    }
    message = {
        "id": message_id, "chat_id": chat_id, "sender_id": user_id,
        "body": caption.strip(), "created_at": _iso_now(now),
        "status": "sent", "attachment": attachment,
    }
    await chat_socket_hub.publish(chat_id, {"type": "message.new", "message": message})
    return {"success": True, "message": message, "attachment": attachment}


@app.get("/chats/{chat_id}/attachments/{attachment_id}")
async def download_chat_attachment(
    chat_id: str,
    attachment_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> FileResponse:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("""
            SELECT original_name, media_type, storage_name
            FROM attachments WHERE id=? AND chat_id=?
        """, (attachment_id, chat_id))
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Вложение не найдено.")
    storage_path = _attachment_storage_dir() / row[2]
    if not storage_path.is_file():
        raise HTTPException(status_code=404, detail="Файл больше недоступен на сервере.")
    return FileResponse(
        storage_path, media_type=row[1], filename=row[0],
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@app.get("/chats")
async def list_chats(
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT c.id, c.chat_type, c.title, c.created_at,
                   (SELECT m.body FROM messages m WHERE m.chat_id=c.id AND m.deleted_at IS NULL
                    ORDER BY m.created_at DESC LIMIT 1) AS last_message,
                   (SELECT m.created_at FROM messages m WHERE m.chat_id=c.id AND m.deleted_at IS NULL
                    ORDER BY m.created_at DESC LIMIT 1) AS last_message_at
            FROM chats c JOIN chat_members cm ON cm.chat_id=c.id
            WHERE cm.user_id=?
            ORDER BY COALESCE(last_message_at, c.created_at) DESC
        """, (user_id,))
        rows = await cur.fetchall()
    return {"success": True, "chats": [{
        "id": row[0], "type": row[1], "title": row[2],
        "created_at": _iso_now(row[3]), "last_message": row[4] or "",
        "last_message_at": _iso_now(row[5]) if row[5] else None,
    } for row in rows]}


@app.get("/chats/{chat_id}/messages")
async def get_messages(
    chat_id: str,
    before: int | None = None,
    limit: int = 50,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    if len(chat_id) > 64:
        raise HTTPException(status_code=404, detail="Чат не найден.")
    limit = max(1, min(limit, 100))
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        if before is None:
            cur = await con.execute("""
                SELECT m.id, m.sender_id, m.body, m.created_at, m.edited_at,
                       m.forwarded_from_id, a.id, a.original_name, a.media_type,
                       a.size_bytes, a.sha256, m.gift_instance_id, gc.gift_id,
                       gc.name, gc.emoji, gc.rarity, gc.stars_price, gi.owner_id
                FROM messages m LEFT JOIN attachments a ON a.id=m.attachment_id
                LEFT JOIN gift_instances gi ON gi.instance_id=m.gift_instance_id
                LEFT JOIN gift_catalog gc ON gc.gift_id=gi.gift_id
                WHERE m.chat_id=? AND m.deleted_at IS NULL
                ORDER BY m.created_at DESC LIMIT ?
            """, (chat_id, limit))
        else:
            cur = await con.execute("""
                SELECT m.id, m.sender_id, m.body, m.created_at, m.edited_at,
                       m.forwarded_from_id, a.id, a.original_name, a.media_type,
                       a.size_bytes, a.sha256, m.gift_instance_id, gc.gift_id,
                       gc.name, gc.emoji, gc.rarity, gc.stars_price, gi.owner_id
                FROM messages m LEFT JOIN attachments a ON a.id=m.attachment_id
                LEFT JOIN gift_instances gi ON gi.instance_id=m.gift_instance_id
                LEFT JOIN gift_catalog gc ON gc.gift_id=gi.gift_id
                WHERE m.chat_id=? AND m.deleted_at IS NULL AND m.created_at<?
                ORDER BY m.created_at DESC LIMIT ?
            """, (chat_id, before, limit))
        rows = await cur.fetchall()
    rows.reverse()
    return {"success": True, "messages": [{
        "id": row[0], "sender_id": row[1], "body": row[2],
        "created_at": _iso_now(row[3]),
        "edited_at": _iso_now(row[4]) if row[4] else None,
        "forwarded": row[5] is not None,
        "forwarded_from_id": row[5],
        "attachment": ({
            "id": row[6], "name": row[7], "media_type": row[8],
            "size_bytes": row[9], "sha256": row[10],
            "download_path": f"/chats/{chat_id}/attachments/{row[6]}",
        } if row[6] else None),
        "gift": ({
            "instance_id": row[11], "gift_id": row[12], "name": row[13],
            "emoji": row[14], "rarity": row[15], "stars_price": row[16],
            "owner_id": row[17],
        } if row[11] and row[12] else None),
    } for row in rows]}


@app.post("/chats/{chat_id}/messages")
async def send_message(
    chat_id: str,
    data: SendMessageRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    body = data.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Сообщение не может быть пустым.")
    message_id = uuid.uuid4().hex
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        await con.execute("""
            INSERT INTO messages(id, chat_id, sender_id, body, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (message_id, chat_id, int(session["user_id"]), body, now))
        cur = await con.execute(
            "SELECT user_id FROM chat_members WHERE chat_id=? AND user_id<>?",
            (chat_id, int(session["user_id"])),
        )
        recipients = [int(row[0]) for row in await cur.fetchall()]
        await con.executemany("""
            INSERT INTO message_receipts(message_id, user_id) VALUES (?, ?)
        """, [(message_id, recipient_id) for recipient_id in recipients])
        await con.commit()
    message = {
        "id": message_id, "chat_id": chat_id, "sender_id": int(session["user_id"]),
        "body": body, "created_at": _iso_now(now), "status": "sent",
    }
    await chat_socket_hub.publish(chat_id, {"type": "message.new", "message": message})
    return {"success": True, "message": message}


@app.post("/chats/{chat_id}/read")
async def mark_chat_read(
    chat_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        await con.execute("""
            UPDATE chat_members SET last_read_at=? WHERE chat_id=? AND user_id=?
        """, (now, chat_id, int(session["user_id"])))
        await con.execute("""
            UPDATE message_receipts SET delivered_at=COALESCE(delivered_at, ?), read_at=?
            WHERE user_id=? AND message_id IN (
                SELECT id FROM messages WHERE chat_id=? AND sender_id<>?
            )
        """, (now, now, int(session["user_id"]), chat_id, int(session["user_id"])))
        await con.commit()
    await chat_socket_hub.publish(chat_id, {"type": "chat.read",
                                            "user_id": int(session["user_id"]),
                                            "read_at": _iso_now(now)})
    return {"success": True}


@app.post("/chats/{chat_id}/messages/{message_id}/delivered")
async def mark_message_delivered(
    chat_id: str,
    message_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    user_id = int(session["user_id"])
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, user_id)
        cur = await con.execute("""
            UPDATE message_receipts
            SET delivered_at=COALESCE(delivered_at, ?)
            WHERE message_id=? AND user_id=?
              AND message_id IN (SELECT id FROM messages WHERE chat_id=?)
        """, (now, message_id, user_id, chat_id))
        await con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="Получатель или сообщение не найдены.")
    await chat_socket_hub.publish(chat_id, {
        "type": "message.delivered", "message_id": message_id,
        "user_id": user_id, "delivered_at": _iso_now(now),
    })
    return {"success": True}


@app.get("/chats/{chat_id}/messages/{message_id}/receipts")
async def get_message_receipts(
    chat_id: str,
    message_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("""
            SELECT u.account_number, r.delivered_at, r.read_at
            FROM message_receipts r
            JOIN users u ON u.user_id=r.user_id
            WHERE r.message_id=? AND r.message_id IN (
                SELECT id FROM messages WHERE chat_id=?
            )
            ORDER BY r.user_id
        """, (message_id, chat_id))
        rows = await cur.fetchall()
        cur = await con.execute(
            "SELECT 1 FROM messages WHERE id=? AND chat_id=?",
            (message_id, chat_id),
        )
        if await cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Сообщение не найдено.")
    return {"success": True, "receipts": [{
        "account_number": row[0],
        "delivered_at": _iso_now(row[1]) if row[1] else None,
        "read_at": _iso_now(row[2]) if row[2] else None,
    } for row in rows]}


@app.patch("/chats/{chat_id}/messages/{message_id}")
async def edit_message(
    chat_id: str,
    message_id: str,
    data: EditMessageRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    body = data.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Сообщение не может быть пустым.")
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("""
            UPDATE messages SET body=?, edited_at=?
            WHERE id=? AND chat_id=? AND sender_id=? AND deleted_at IS NULL
        """, (body, now, message_id, chat_id, int(session["user_id"])))
        await con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="Сообщение не найдено или нельзя редактировать.")
    event_message = {"id": message_id, "chat_id": chat_id, "body": body,
                     "edited_at": _iso_now(now), "sender_id": int(session["user_id"])}
    await chat_socket_hub.publish(chat_id, {"type": "message.edited", "message": event_message})
    return {"success": True, "message": {"id": message_id, "body": body, "edited_at": _iso_now(now)}}


@app.delete("/chats/{chat_id}/messages/{message_id}")
async def delete_message(
    chat_id: str,
    message_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("""
            UPDATE messages SET body='', deleted_at=?
            WHERE id=? AND chat_id=? AND sender_id=? AND deleted_at IS NULL
        """, (now, message_id, chat_id, int(session["user_id"])))
        await con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="Сообщение не найдено или нельзя удалить.")
    await chat_socket_hub.publish(chat_id, {"type": "message.deleted",
                                            "message_id": message_id,
                                            "chat_id": chat_id})
    return {"success": True}


@app.post("/chats/{chat_id}/messages/{message_id}/forward")
async def forward_message(
    chat_id: str,
    message_id: str,
    data: ForwardMessageRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    user_id = int(session["user_id"])
    now = int(time.time())
    new_id = uuid.uuid4().hex
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, user_id)
        await _require_chat_member(con, data.target_chat_id, user_id)
        cur = await con.execute("""
            SELECT body, attachment_id FROM messages
            WHERE id=? AND chat_id=? AND deleted_at IS NULL
        """, (message_id, chat_id))
        row = await cur.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Исходное сообщение не найдено.")
        forwarded_attachment = None
        forwarded_attachment_id = None
        if row[1]:
            cur = await con.execute("""
                SELECT original_name, media_type, size_bytes, sha256, storage_name
                FROM attachments WHERE id=? AND chat_id=?
            """, (row[1], chat_id))
            source_attachment = await cur.fetchone()
            if source_attachment is not None:
                forwarded_attachment_id = uuid.uuid4().hex
                await con.execute("""
                    INSERT INTO attachments(id, chat_id, uploader_id, original_name, media_type,
                                             size_bytes, sha256, storage_name, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (forwarded_attachment_id, data.target_chat_id, user_id,
                      source_attachment[0], source_attachment[1], source_attachment[2],
                      source_attachment[3], source_attachment[4], now))
                forwarded_attachment = {
                    "id": forwarded_attachment_id, "name": source_attachment[0],
                    "media_type": source_attachment[1], "size_bytes": source_attachment[2],
                    "sha256": source_attachment[3],
                    "download_path": f"/chats/{data.target_chat_id}/attachments/{forwarded_attachment_id}",
                }
        await con.execute("""
            INSERT INTO messages(id, chat_id, sender_id, body, created_at,
                                 forwarded_from_id, attachment_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (new_id, data.target_chat_id, user_id, row[0], now,
              message_id, forwarded_attachment_id))
        cur = await con.execute(
            "SELECT user_id FROM chat_members WHERE chat_id=? AND user_id<>?",
            (data.target_chat_id, user_id),
        )
        recipients = [int(row[0]) for row in await cur.fetchall()]
        await con.executemany("""
            INSERT INTO message_receipts(message_id, user_id) VALUES (?, ?)
        """, [(new_id, recipient_id) for recipient_id in recipients])
        await con.commit()
    message = {"id": new_id, "chat_id": data.target_chat_id, "sender_id": user_id,
               "body": row[0], "created_at": _iso_now(now), "forwarded": True,
               "forwarded_from_id": message_id, "attachment": forwarded_attachment}
    await chat_socket_hub.publish(data.target_chat_id, {"type": "message.new", "message": message})
    return {"success": True, "message": message}


@app.post("/chats/{chat_id}/messages/{message_id}/reactions")
async def add_message_reaction(
    chat_id: str,
    message_id: str,
    data: ReactMessageRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    reaction = data.reaction.strip()
    if not reaction or len(reaction) > 16:
        raise HTTPException(status_code=422, detail="Некорректная реакция.")
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, user_id)
        cur = await con.execute("""
            SELECT 1 FROM messages WHERE id=? AND chat_id=? AND deleted_at IS NULL
        """, (message_id, chat_id))
        if await cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Сообщение не найдено.")
        await con.execute("""
            INSERT OR IGNORE INTO message_reactions(message_id, user_id, reaction, created_at)
            VALUES (?, ?, ?, ?)
        """, (message_id, user_id, reaction, int(time.time())))
        await con.commit()
        cur = await con.execute("""
            SELECT reaction, COUNT(*) FROM message_reactions
            WHERE message_id=? GROUP BY reaction ORDER BY reaction
        """, (message_id,))
        rows = await cur.fetchall()
    reactions = [{"reaction": row[0], "count": row[1]} for row in rows]
    await chat_socket_hub.publish(chat_id, {"type": "message.reactions",
                                            "message_id": message_id,
                                            "reactions": reactions})
    return {"success": True, "reactions": reactions}


@app.delete("/chats/{chat_id}/messages/{message_id}/reactions/{reaction}")
async def remove_message_reaction(
    chat_id: str,
    message_id: str,
    reaction: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, user_id)
        cur = await con.execute("""
            DELETE FROM message_reactions
            WHERE message_id=? AND user_id=? AND reaction=?
              AND message_id IN (SELECT id FROM messages WHERE chat_id=?)
        """, (message_id, user_id, reaction, chat_id))
        await con.commit()
        cur = await con.execute("""
            SELECT reaction, COUNT(*) FROM message_reactions
            WHERE message_id=? GROUP BY reaction ORDER BY reaction
        """, (message_id,))
        rows = await cur.fetchall()
    await chat_socket_hub.publish(
        chat_id,
        {"type": "message.reactions", "message_id": message_id,
         "reactions": [{"reaction": row[0], "count": row[1]} for row in rows]},
    )
    return {"success": True}


@app.get("/chats/{chat_id}/messages/{message_id}/reactions")
async def get_message_reactions(
    chat_id: str,
    message_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("""
            SELECT 1 FROM messages WHERE id=? AND chat_id=? AND deleted_at IS NULL
        """, (message_id, chat_id))
        if await cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Сообщение не найдено.")
        cur = await con.execute("""
            SELECT reaction, COUNT(*) FROM message_reactions
            WHERE message_id=? GROUP BY reaction ORDER BY reaction
        """, (message_id,))
        rows = await cur.fetchall()
    return {"success": True, "reactions": [{"reaction": row[0], "count": row[1]} for row in rows]}



class SendGiftRequest(BaseModel):
    gift_id: str = Field(min_length=1, max_length=64)
    recipient_account_number: str | None = Field(default=None, max_length=16)
    message: str = Field(default="", max_length=500)


class TransferCollectibleRequest(BaseModel):
    recipient_account_number: str = Field(min_length=12, max_length=16)


@app.get("/wallet")
async def get_wallet(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("SELECT balance FROM star_wallets WHERE user_id=?", (user_id,))
        wallet = await cur.fetchone()
        if wallet is None:
            raise HTTPException(status_code=404, detail="Кошелёк Stars не найден.")
        cur = await con.execute("""
            SELECT entry_id, delta, reason, reference_id, created_at
            FROM star_ledger WHERE user_id=? ORDER BY created_at DESC LIMIT 50
        """, (user_id,))
        rows = await cur.fetchall()
    return {"success": True, "currency": "STARS", "balance": int(wallet[0]), "history": [{
        "id": row[0], "delta": int(row[1]), "reason": row[2],
        "reference_id": row[3], "created_at": _iso_now(row[4]),
    } for row in rows]}


@app.get("/gifts/catalog")
async def get_gift_catalog() -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT gift_id, name, description, emoji, stars_price, rarity, collectible, transferable
            FROM gift_catalog WHERE active=1 ORDER BY stars_price, gift_id
        """)
        rows = await cur.fetchall()
    return {"success": True, "currency": "STARS", "gifts": [{
        "gift_id": row[0], "name": row[1], "description": row[2], "emoji": row[3],
        "stars_price": int(row[4]), "rarity": row[5],
        "collectible": bool(row[6]), "transferable": bool(row[7]),
    } for row in rows]}


@app.get("/collectibles")
async def get_collectibles(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT gi.instance_id, gi.gift_id, gc.name, gc.emoji, gc.rarity,
                   gc.transferable, gi.from_user_id, gi.chat_id, gi.message_id,
                   gi.created_at, u.account_number
            FROM gift_instances gi JOIN gift_catalog gc ON gc.gift_id=gi.gift_id
            LEFT JOIN users u ON u.user_id=gi.from_user_id
            WHERE gi.owner_id=? ORDER BY gi.created_at DESC
        """, (int(session["user_id"]),))
        rows = await cur.fetchall()
    return {"success": True, "collectibles": [{
        "instance_id": row[0], "gift_id": row[1], "name": row[2], "emoji": row[3],
        "rarity": row[4], "transferable": bool(row[5]), "from_user_id": row[6],
        "chat_id": row[7], "message_id": row[8], "created_at": _iso_now(row[9]),
        "from_account_number": row[10] or "",
    } for row in rows]}


@app.post("/chats/{chat_id}/gifts")
async def send_chat_gift(chat_id: str, data: SendGiftRequest,
                         session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    sender_id = int(session["user_id"])
    now = int(time.time())
    message_id, instance_id = uuid.uuid4().hex, uuid.uuid4().hex
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        await _require_chat_member(con, chat_id, sender_id)
        cur = await con.execute("SELECT chat_type FROM chats WHERE id=?", (chat_id,))
        chat = await cur.fetchone()
        if chat is None:
            await con.rollback()
            raise HTTPException(status_code=404, detail="Чат не найден.")
        cur = await con.execute("""
            SELECT cm.user_id, u.account_number FROM chat_members cm
            JOIN users u ON u.user_id=cm.user_id
            WHERE cm.chat_id=? AND cm.user_id<>? ORDER BY cm.joined_at
        """, (chat_id, sender_id))
        peers = await cur.fetchall()
        if not peers:
            await con.rollback()
            raise HTTPException(status_code=409, detail="В чате нет получателя подарка.")
        if chat[0] == "private":
            recipient_id = int(peers[0][0])
            if data.recipient_account_number and data.recipient_account_number != peers[0][1]:
                await con.rollback()
                raise HTTPException(status_code=422, detail="Получатель не совпадает с участником личного чата.")
        else:
            if not data.recipient_account_number:
                await con.rollback()
                raise HTTPException(status_code=422, detail="Для группового чата укажи номер получателя.")
            recipient = next((row for row in peers if row[1] == data.recipient_account_number), None)
            if recipient is None:
                await con.rollback()
                raise HTTPException(status_code=404, detail="Получатель не состоит в этой группе.")
            recipient_id = int(recipient[0])
        cur = await con.execute("""
            SELECT gift_id, name, emoji, stars_price, rarity, transferable
            FROM gift_catalog WHERE gift_id=? AND active=1
        """, (data.gift_id,))
        gift = await cur.fetchone()
        if gift is None:
            await con.rollback()
            raise HTTPException(status_code=404, detail="Подарок не найден.")
        cur = await con.execute("""
            UPDATE star_wallets SET balance=balance-?, updated_at=?
            WHERE user_id=? AND balance>=?
        """, (int(gift[3]), now, sender_id, int(gift[3])))
        if cur.rowcount != 1:
            await con.rollback()
            raise HTTPException(status_code=409, detail="Недостаточно Stars для этого подарка.")
        await con.execute("""
            INSERT INTO star_ledger(entry_id, user_id, delta, reason, reference_id, created_at)
            VALUES (?, ?, ?, 'gift_sent', ?, ?)
        """, (uuid.uuid4().hex, sender_id, -int(gift[3]), instance_id, now))
        await con.execute("""
            INSERT INTO gift_instances
            (instance_id, gift_id, owner_id, from_user_id, chat_id, message_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (instance_id, gift[0], recipient_id, sender_id, chat_id, message_id, now))
        body = data.message.strip() or f"{gift[2]} Подарок: {gift[1]}"
        await con.execute("""
            INSERT INTO messages(id, chat_id, sender_id, body, created_at, gift_instance_id)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (message_id, chat_id, sender_id, body, now, instance_id))
        await con.executemany("INSERT INTO message_receipts(message_id, user_id) VALUES (?, ?)",
                              [(message_id, int(row[0])) for row in peers])
        cur = await con.execute("SELECT balance FROM star_wallets WHERE user_id=?", (sender_id,))
        new_balance = int((await cur.fetchone())[0])
        await con.commit()
    gift_payload = {
        "instance_id": instance_id, "gift_id": gift[0], "name": gift[1],
        "emoji": gift[2], "stars_price": int(gift[3]), "rarity": gift[4],
        "transferable": bool(gift[5]), "owner_id": recipient_id,
    }
    message = {"id": message_id, "chat_id": chat_id, "sender_id": sender_id,
               "body": body, "created_at": _iso_now(now), "status": "sent",
               "gift": gift_payload}
    await chat_socket_hub.publish(chat_id, {"type": "message.new", "message": message})
    return {"success": True, "message": message, "balance": new_balance}


@app.post("/collectibles/{instance_id}/transfer")
async def transfer_collectible(instance_id: str, data: TransferCollectibleRequest,
                                session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    sender_id = int(session["user_id"])
    recipient_number = data.recipient_account_number.strip()
    if not recipient_number.startswith("+") or not recipient_number[1:].isdigit():
        raise HTTPException(status_code=422, detail="Некорректный номер получателя.")
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        cur = await con.execute("SELECT user_id FROM users WHERE account_number=?", (recipient_number,))
        recipient = await cur.fetchone()
        if recipient is None:
            await con.rollback()
            raise HTTPException(status_code=404, detail="Аккаунт получателя не найден.")
        recipient_id = int(recipient[0])
        if recipient_id == sender_id:
            await con.rollback()
            raise HTTPException(status_code=422, detail="Нельзя передать предмет самому себе.")
        cur = await con.execute("""
            SELECT gi.gift_id, gc.name, gc.transferable
            FROM gift_instances gi JOIN gift_catalog gc ON gc.gift_id=gi.gift_id
            WHERE gi.instance_id=? AND gi.owner_id=?
        """, (instance_id, sender_id))
        item = await cur.fetchone()
        if item is None:
            await con.rollback()
            raise HTTPException(status_code=404, detail="Коллекционный предмет не найден у этого владельца.")
        if not item[2]:
            await con.rollback()
            raise HTTPException(status_code=403, detail="Этот предмет нельзя передавать.")
        await con.execute("UPDATE gift_instances SET owner_id=? WHERE instance_id=? AND owner_id=?",
                          (recipient_id, instance_id, sender_id))
        await con.execute("""
            INSERT INTO gift_transfer_events(event_id, instance_id, from_user_id, to_user_id, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (uuid.uuid4().hex, instance_id, sender_id, recipient_id, now))
        await con.commit()
    return {"success": True, "instance_id": instance_id, "gift_id": item[0],
            "name": item[1], "from_user_id": sender_id, "to_user_id": recipient_id,
            "transferred_at": _iso_now(now)}


@app.get("/collectibles/{instance_id}/history")
async def collectible_history(instance_id: str,
                              session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT 1 FROM gift_instances WHERE instance_id=? AND (owner_id=? OR from_user_id=?)
        """, (instance_id, user_id, user_id))
        if await cur.fetchone() is None:
            cur = await con.execute("""
                SELECT 1 FROM gift_transfer_events
                WHERE instance_id=? AND (from_user_id=? OR to_user_id=?)
            """, (instance_id, user_id, user_id))
            if await cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="История предмета недоступна.")
        cur = await con.execute("""
            SELECT e.from_user_id, a.account_number, e.to_user_id, b.account_number, e.created_at
            FROM gift_transfer_events e
            JOIN users a ON a.user_id=e.from_user_id
            JOIN users b ON b.user_id=e.to_user_id
            WHERE e.instance_id=? ORDER BY e.created_at
        """, (instance_id,))
        rows = await cur.fetchall()
    return {"success": True, "history": [{
        "from_user_id": row[0], "from_account_number": row[1],
        "to_user_id": row[2], "to_account_number": row[3],
        "transferred_at": _iso_now(row[4]),
    } for row in rows]}


async def _require_group_manager(con: aiosqlite.Connection, chat_id: str, user_id: int) -> None:
    cur = await con.execute("""
        SELECT cm.role FROM chat_members cm
        JOIN chats c ON c.id=cm.chat_id
        WHERE cm.chat_id=? AND cm.user_id=? AND c.chat_type='group'
    """, (chat_id, user_id))
    row = await cur.fetchone()
    if row is None or row[0] not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Недостаточно прав администратора группы.")


@app.post("/groups")
async def create_group(
    data: CreateGroupRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    owner_id = int(session["user_id"])
    numbers = list(dict.fromkeys(item.strip() for item in data.member_account_numbers))
    async with aiosqlite.connect(DB_PATH) as con:
        member_ids = [owner_id]
        for number in numbers:
            if not number.startswith("+") or not number[1:].isdigit() or not 11 <= len(number[1:]) <= 13:
                raise HTTPException(status_code=422, detail="Некорректный номер участника.")
            cur = await con.execute("SELECT user_id FROM users WHERE account_number=?", (number,))
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Один из аккаунтов не найден.")
            member_id = int(row[0])
            if member_id not in member_ids:
                member_ids.append(member_id)
        if len(member_ids) < 2:
            raise HTTPException(status_code=422, detail="Для группы нужен хотя бы один другой участник.")
        chat_id = uuid.uuid4().hex
        now = int(time.time())
        await con.execute(
            "INSERT INTO chats(id, chat_type, title, created_at) VALUES (?, 'group', ?, ?)",
            (chat_id, data.title.strip(), now),
        )
        await con.executemany("""
            INSERT INTO chat_members(chat_id, user_id, joined_at, role)
            VALUES (?, ?, ?, ?)
        """, [(chat_id, member_id, now, "owner" if member_id == owner_id else "member")
              for member_id in member_ids])
        await con.commit()
    return {"success": True, "chat": {"id": chat_id, "type": "group", "title": data.title.strip(),
                                      "member_count": len(member_ids)}}


@app.post("/groups/{chat_id}/members")
async def add_group_members(
    chat_id: str,
    data: AddGroupMembersRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    user_id = int(session["user_id"])
    numbers = list(dict.fromkeys(item.strip() for item in data.member_account_numbers))
    now = int(time.time())
    added = 0
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_group_manager(con, chat_id, user_id)
        for number in numbers:
            if not number.startswith("+") or not number[1:].isdigit() or not 11 <= len(number[1:]) <= 13:
                raise HTTPException(status_code=422, detail="Некорректный номер участника.")
            cur = await con.execute("SELECT user_id FROM users WHERE account_number=?", (number,))
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Один из аккаунтов не найден.")
            try:
                await con.execute("""
                    INSERT INTO chat_members(chat_id, user_id, joined_at, role)
                    VALUES (?, ?, ?, 'member')
                """, (chat_id, int(row[0]), now))
                added += 1
            except aiosqlite.IntegrityError:
                continue
        await con.commit()
    return {"success": True, "added": added}


@app.get("/groups/{chat_id}/members")
async def list_group_members(
    chat_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("""
            SELECT u.account_number, u.display_name, cm.role, cm.joined_at
            FROM chat_members cm JOIN users u ON u.user_id=cm.user_id
            JOIN chats c ON c.id=cm.chat_id
            WHERE cm.chat_id=? AND c.chat_type='group'
            ORDER BY CASE cm.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, cm.joined_at
        """, (chat_id,))
        rows = await cur.fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="Группа не найдена.")
    return {"success": True, "members": [{
        "account_number": row[0], "display_name": row[1] or "",
        "role": row[2], "joined_at": _iso_now(row[3]),
    } for row in rows]}


@app.patch("/groups/{chat_id}")
async def rename_group(
    chat_id: str,
    data: RenameGroupRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_group_manager(con, chat_id, int(session["user_id"]))
        await con.execute("UPDATE chats SET title=? WHERE id=?", (data.title.strip(), chat_id))
        await con.commit()
    return {"success": True}


@app.delete("/groups/{chat_id}/members/{account_number}")
async def remove_group_member(
    chat_id: str,
    account_number: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_group_manager(con, chat_id, int(session["user_id"]))
        cur = await con.execute("SELECT user_id FROM users WHERE account_number=?", (account_number,))
        target = await cur.fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="Аккаунт не найден.")
        if int(target[0]) == int(session["user_id"]):
            raise HTTPException(status_code=400, detail="Владелец должен передать права или удалить группу.")
        cur = await con.execute(
            "DELETE FROM chat_members WHERE chat_id=? AND user_id=? AND role<>'owner'",
            (chat_id, int(target[0])),
        )
        await con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="Участник не найден.")
    return {"success": True}


@app.post("/groups/{chat_id}/leave")
async def leave_group(
    chat_id: str,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, bool]:
    async with aiosqlite.connect(DB_PATH) as con:
        await _require_chat_member(con, chat_id, int(session["user_id"]))
        cur = await con.execute("SELECT role FROM chat_members WHERE chat_id=? AND user_id=?",
                                (chat_id, int(session["user_id"])))
        row = await cur.fetchone()
        if row and row[0] == "owner":
            raise HTTPException(status_code=400, detail="Владелец не может покинуть группу без передачи прав.")
        await con.execute("DELETE FROM chat_members WHERE chat_id=? AND user_id=?",
                          (chat_id, int(session["user_id"])))
        await con.commit()
    return {"success": True}

# --- Stars, Gram, gifts and collectible NFT API -----------------------------

class WalletTransferRequest(BaseModel):
    recipient_account_number: str = Field(min_length=12, max_length=14)
    currency: str = Field(min_length=1, max_length=16)
    amount: int = Field(gt=0, le=1_000_000_000_000_000_000)


class GiftSendRequest(BaseModel):
    recipient_account_number: str = Field(min_length=12, max_length=14)
    gift_type: str = Field(min_length=1, max_length=32)
    message: str = Field(default="", max_length=256)


class NftTransferRequest(BaseModel):
    recipient_account_number: str = Field(min_length=12, max_length=14)


class AdminGrantRequest(BaseModel):
    account_number: str = Field(min_length=12, max_length=14)
    currency: str = Field(min_length=1, max_length=16)
    amount: int = Field(gt=0, le=1_000_000_000_000_000_000)


class AdminMintNftRequest(BaseModel):
    account_number: str = Field(min_length=12, max_length=14)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    rarity: str = Field(default="common", min_length=1, max_length=24)


CURRENCIES = {"STARS", "GRAM"}
GIFT_CATALOGUE = {
    "tulip": {"id": "tulip", "title": "Тюльпан", "emoji": "🌷", "stars_price": 15},
    "cake": {"id": "cake", "title": "Торт", "emoji": "🎂", "stars_price": 50},
    "star": {"id": "star", "title": "Звезда", "emoji": "⭐", "stars_price": 100},
}


async def _find_user_id(con: aiosqlite.Connection, account_number: str) -> int:
    cur = await con.execute("SELECT user_id FROM users WHERE account_number=?", (account_number.strip(),))
    row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Аккаунт получателя не найден.")
    return int(row[0])


async def _ensure_wallet(con: aiosqlite.Connection, user_id: int) -> None:
    for currency in CURRENCIES:
        await con.execute(
            "INSERT OR IGNORE INTO wallet_balances(user_id, currency, balance) VALUES (?, ?, 0)",
            (user_id, currency),
        )


async def _wallet_payload(con: aiosqlite.Connection, user_id: int) -> dict[str, int]:
    await _ensure_wallet(con, user_id)
    cur = await con.execute(
        "SELECT currency, balance FROM wallet_balances WHERE user_id=?",
        (user_id,),
    )
    return {str(row[0]): int(row[1]) for row in await cur.fetchall()}


def _admin_authorized(request: Request) -> bool:
    expected = os.environ.get("KRUTOGRAM_ADMIN_KEY", "")
    supplied = request.headers.get("X-Krutogram-Admin-Key", "")
    return bool(expected) and hmac.compare_digest(expected, supplied)


@app.get("/wallet")
async def get_wallet(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        balances = await _wallet_payload(con, user_id)
        cur = await con.execute("""
            SELECT id, currency, amount, entry_type, reference_id, created_at
            FROM wallet_ledger WHERE user_id=? ORDER BY created_at DESC LIMIT 50
        """, (user_id,))
        rows = await cur.fetchall()
        await con.commit()
    return {"success": True, "balances": balances, "transactions": [
        {"id": row[0], "currency": row[1], "amount": int(row[2]),
         "type": row[3], "reference_id": row[4], "created_at": _iso_now(row[5])}
        for row in rows
    ]}


@app.post("/wallet/transfer")
async def transfer_currency(
    data: WalletTransferRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    currency = data.currency.strip().upper()
    if currency not in CURRENCIES:
        raise HTTPException(status_code=422, detail="Поддерживаются только Stars и Gram.")
    sender_id = int(session["user_id"])
    reference = uuid.uuid4().hex
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        recipient_id = await _find_user_id(con, data.recipient_account_number)
        if recipient_id == sender_id:
            await con.rollback()
            raise HTTPException(status_code=400, detail="Нельзя переводить валюту самому себе.")
        await _ensure_wallet(con, sender_id)
        await _ensure_wallet(con, recipient_id)
        cur = await con.execute(
            "SELECT balance FROM wallet_balances WHERE user_id=? AND currency=?",
            (sender_id, currency),
        )
        balance = int((await cur.fetchone())[0])
        if balance < data.amount:
            await con.rollback()
            raise HTTPException(status_code=409, detail="Недостаточно средств.")
        await con.execute(
            "UPDATE wallet_balances SET balance=balance-? WHERE user_id=? AND currency=?",
            (data.amount, sender_id, currency),
        )
        await con.execute(
            "UPDATE wallet_balances SET balance=balance+? WHERE user_id=? AND currency=?",
            (data.amount, recipient_id, currency),
        )
        await con.executemany("""
            INSERT INTO wallet_ledger(id, user_id, currency, amount, entry_type, reference_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (uuid.uuid4().hex, sender_id, currency, -data.amount, "transfer_out", reference, now),
            (uuid.uuid4().hex, recipient_id, currency, data.amount, "transfer_in", reference, now),
        ])
        balances = await _wallet_payload(con, sender_id)
        await con.commit()
    return {"success": True, "reference_id": reference, "balances": balances}


@app.get("/gifts/catalog")
async def gifts_catalog() -> dict[str, Any]:
    return {"success": True, "gifts": list(GIFT_CATALOGUE.values())}


@app.post("/gifts/send")
async def send_gift(
    data: GiftSendRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    gift = GIFT_CATALOGUE.get(data.gift_type)
    if gift is None:
        raise HTTPException(status_code=404, detail="Подарок не найден.")
    sender_id = int(session["user_id"])
    now = int(time.time())
    gift_id = uuid.uuid4().hex
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        recipient_id = await _find_user_id(con, data.recipient_account_number)
        if recipient_id == sender_id:
            await con.rollback()
            raise HTTPException(status_code=400, detail="Нельзя отправить подарок самому себе.")
        await _ensure_wallet(con, sender_id)
        cur = await con.execute(
            "SELECT balance FROM wallet_balances WHERE user_id=? AND currency='STARS'",
            (sender_id,),
        )
        balance = int((await cur.fetchone())[0])
        price = int(gift["stars_price"])
        if balance < price:
            await con.rollback()
            raise HTTPException(status_code=409, detail="Недостаточно Stars для подарка.")
        await con.execute(
            "UPDATE wallet_balances SET balance=balance-? WHERE user_id=? AND currency='STARS'",
            (price, sender_id),
        )
        await con.execute("""
            INSERT INTO gifts(id, sender_id, recipient_id, gift_type, stars_price, message, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (gift_id, sender_id, recipient_id, data.gift_type, price, data.message.strip(), now))
        await con.execute("""
            INSERT INTO wallet_ledger(id, user_id, currency, amount, entry_type, reference_id, created_at)
            VALUES (?, ?, 'STARS', ?, 'gift_sent', ?, ?)
        """, (uuid.uuid4().hex, sender_id, -price, gift_id, now))
        balances = await _wallet_payload(con, sender_id)
        await con.commit()
    return {"success": True, "gift": {"id": gift_id, **gift, "message": data.message.strip()},
            "balances": balances}


@app.get("/gifts")
async def get_gifts(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("SELECT account_number FROM users WHERE user_id=?", (user_id,))
        account_row = await cur.fetchone()
        current_account_number = str(account_row[0]) if account_row else ""
        cur = await con.execute("""
            SELECT g.id, g.gift_type, g.stars_price, g.message, g.created_at,
                   s.account_number, r.account_number
            FROM gifts g
            JOIN users s ON s.user_id=g.sender_id
            JOIN users r ON r.user_id=g.recipient_id
            WHERE g.sender_id=? OR g.recipient_id=?
            ORDER BY g.created_at DESC LIMIT 100
        """, (user_id, user_id))
        rows = await cur.fetchall()
    return {"success": True, "gifts": [
        {"id": row[0], "gift": GIFT_CATALOGUE.get(row[1], {"id": row[1]}),
         "stars_price": int(row[2]), "message": row[3],
         "created_at": _iso_now(row[4]), "sender_account_number": row[5],
         "recipient_account_number": row[6], "received": row[6] == current_account_number}
        for row in rows
    ]}


@app.get("/nfts")
async def get_nfts(session: dict[str, Any] = Depends(_current_session)) -> dict[str, Any]:
    user_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT id, name, description, rarity, minted_at, transferred_at
            FROM nfts WHERE owner_id=? ORDER BY minted_at DESC
        """, (user_id,))
        rows = await cur.fetchall()
    return {"success": True, "nfts": [
        {"id": row[0], "name": row[1], "description": row[2],
         "rarity": row[3], "minted_at": _iso_now(row[4]),
         "transferred_at": _iso_now(row[5]) if row[5] else None}
        for row in rows
    ]}


@app.post("/nfts/{nft_id}/transfer")
async def transfer_nft(
    nft_id: str,
    data: NftTransferRequest,
    session: dict[str, Any] = Depends(_current_session),
) -> dict[str, Any]:
    if not nft_id or len(nft_id) > 64:
        raise HTTPException(status_code=422, detail="Некорректный NFT.")
    sender_id = int(session["user_id"])
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        recipient_id = await _find_user_id(con, data.recipient_account_number)
        if recipient_id == sender_id:
            await con.rollback()
            raise HTTPException(status_code=400, detail="NFT уже принадлежит тебе.")
        cur = await con.execute(
            "UPDATE nfts SET owner_id=?, transferred_at=? WHERE id=? AND owner_id=?",
            (recipient_id, int(time.time()), nft_id, sender_id),
        )
        if cur.rowcount != 1:
            await con.rollback()
            raise HTTPException(status_code=404, detail="NFT не найден в твоей коллекции.")
        await con.commit()
    return {"success": True, "nft_id": nft_id, "owner_account_number": data.recipient_account_number}


@app.post("/admin/economy/grant")
async def admin_grant_currency(data: AdminGrantRequest, request: Request) -> dict[str, Any]:
    if not _admin_authorized(request):
        raise HTTPException(status_code=403, detail="Административный доступ не настроен или неверен.")
    currency = data.currency.strip().upper()
    if currency not in CURRENCIES:
        raise HTTPException(status_code=422, detail="Поддерживаются только Stars и Gram.")
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        user_id = await _find_user_id(con, data.account_number)
        await _ensure_wallet(con, user_id)
        await con.execute(
            "UPDATE wallet_balances SET balance=balance+? WHERE user_id=? AND currency=?",
            (data.amount, user_id, currency),
        )
        await con.execute("""
            INSERT INTO wallet_ledger(id, user_id, currency, amount, entry_type, reference_id, created_at)
            VALUES (?, ?, ?, ?, 'admin_grant', ?, ?)
        """, (uuid.uuid4().hex, user_id, currency, data.amount, "admin", int(time.time())))
        balances = await _wallet_payload(con, user_id)
        await con.commit()
    return {"success": True, "balances": balances}


@app.post("/admin/nfts/mint")
async def admin_mint_nft(data: AdminMintNftRequest, request: Request) -> dict[str, Any]:
    if not _admin_authorized(request):
        raise HTTPException(status_code=403, detail="Административный доступ не настроен или неверен.")
    nft_id = uuid.uuid4().hex
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as con:
        await con.execute("BEGIN IMMEDIATE")
        owner_id = await _find_user_id(con, data.account_number)
        await con.execute("""
            INSERT INTO nfts(id, owner_id, name, description, rarity, minted_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (nft_id, owner_id, data.name.strip(), data.description.strip(),
              data.rarity.strip().lower(), now))
        await con.commit()
    return {"success": True, "nft": {"id": nft_id, "name": data.name.strip(),
            "description": data.description.strip(), "rarity": data.rarity.strip().lower(),
            "minted_at": _iso_now(now)}}

