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
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("KRUTOGRAM_DB_PATH", str(ROOT / "data" / "krutogram.db")))
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
PASSWORD_ITERATIONS = 250_000
RANDOM_SUFFIX_DIGITS = 10
bearer = HTTPBearer(auto_error=False)


def _country_catalogue() -> list[dict[str, str]]:
    countries: list[dict[str, str]] = []
    for calling_code, regions in phonenumbers.COUNTRY_CODE_TO_REGION_CODE.items():
        for region in regions:
            if region == "001":
                continue
            country = pycountry.countries.get(alpha_2=region)
            if country is None:
                continue
            countries.append({
                "iso2": region,
                "name": country.name,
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
            CREATE INDEX IF NOT EXISTS idx_app_sessions_token
            ON app_sessions(token_hash)
        """)
        await con.commit()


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
async def register(data: RegisterRequest) -> dict[str, Any]:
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
async def login(data: LoginRequest) -> dict[str, Any]:
    number = data.account_number.strip()
    if not number.startswith("+") or not number[1:].isdigit() or not 11 <= len(number[1:]) <= 13:
        raise HTTPException(status_code=422, detail="Некорректный номер аккаунта.")

    async with aiosqlite.connect(DB_PATH) as con:
        cur = await con.execute("""
            SELECT user_id, app_password_hash
            FROM users WHERE account_number=?
        """, (number,))
        row = await cur.fetchone()
        if row is None or not _verify_password(data.password, row[1]):
            raise HTTPException(status_code=401, detail="Неверный номер аккаунта или пароль.")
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
