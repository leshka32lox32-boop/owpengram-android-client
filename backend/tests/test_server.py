import asyncio
import re

import aiosqlite
import httpx
import pytest

import backend.server as api


def run(coro):
    return asyncio.run(coro)


def test_country_catalogue_has_international_calling_codes():
    codes = {item["calling_code"] for item in api.COUNTRIES}
    assert "+1" in codes
    assert "+44" in codes
    assert "+81" in codes


def test_generated_account_number_uses_selected_prefix_and_random_suffix():
    first = api._generate_account_number("+44")
    second = api._generate_account_number("+44")
    assert re.fullmatch(r"\+44\d{10}", first)
    assert re.fullmatch(r"\+44\d{10}", second)
    assert first != second


def test_password_hash_verification():
    stored = api._hash_password("correct-horse-battery")
    assert api._verify_password("correct-horse-battery", stored)
    assert not api._verify_password("wrong-password", stored)


@pytest.mark.parametrize("calling_code", ["", "KR", "+999", "0044"])
def test_rejects_invalid_calling_codes(calling_code):
    with pytest.raises(Exception):
        api._validate_calling_code(calling_code)


def test_registration_login_sessions_and_logout(tmp_path, monkeypatch):
    async def scenario():
        db_path = tmp_path / "krutogram-test.db"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        await api._ensure_schema()

        async with aiosqlite.connect(db_path) as con:
            await con.execute(
                "INSERT INTO users(user_id, username, display_name) VALUES (?, ?, ?)",
                (77, "test_user", "Test User"),
            )
            await con.execute(
                "INSERT INTO app_link_codes(code, user_id, expires_at, used) VALUES (?, ?, ?, 0)",
                ("12345678", 77, 4_000_000_000),
            )
            await con.commit()

        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            countries = await client.get("/meta/countries")
            assert countries.status_code == 200
            assert any(item["calling_code"] == "+44" for item in countries.json()["countries"])

            registered = await client.post("/auth/register", json={
                "country_calling_code": "+44",
                "code": "12345678",
                "password": "correct-horse-battery",
            })
            assert registered.status_code == 200
            first = registered.json()
            number = first["account"]["account_number"]
            assert re.fullmatch(r"\+44\d{10}", number)
            token = first["access_token"]

            me = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me.status_code == 200
            assert me.json()["account"]["account_number"] == number
            assert me.json()["account"]["premium"] is True

            second_login = await client.post("/auth/login", json={
                "account_number": number,
                "password": "correct-horse-battery",
            })
            assert second_login.status_code == 200
            second = second_login.json()

            sessions = await client.get("/auth/sessions", headers={"Authorization": f"Bearer {token}"})
            assert sessions.status_code == 200
            assert len(sessions.json()["sessions"]) == 2

            revoked = await client.delete(
                f"/auth/sessions/{second['session_id']}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert revoked.status_code == 200

            rejected = await client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {second['access_token']}"},
            )
            assert rejected.status_code == 401

            logged_out = await client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
            assert logged_out.status_code == 200
            rejected_after_logout = await client.get(
                "/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert rejected_after_logout.status_code == 401

    run(scenario())
