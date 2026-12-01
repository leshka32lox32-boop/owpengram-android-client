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
                "device_label": "Android test device",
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
            assert any(item["device_label"] == "Android test device"
                       for item in sessions.json()["sessions"])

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


def test_login_rate_limit_blocks_repeated_password_guesses(tmp_path, monkeypatch):
    async def scenario():
        db_path = tmp_path / "krutogram-login-limit.db"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        await api._ensure_schema()
        async with aiosqlite.connect(db_path) as con:
            await con.execute(
                "INSERT INTO users(user_id, username, display_name) VALUES (?, ?, ?)",
                (88, "rate_limited_user", "Rate Limited"),
            )
            await con.execute(
                "INSERT INTO app_link_codes(code, user_id, expires_at, used) VALUES (?, ?, ?, 0)",
                ("88776655", 88, 4_000_000_000),
            )
            await con.commit()

        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            registered = await client.post("/auth/register", json={
                "country_calling_code": "+44",
                "code": "88776655",
                "password": "correct-test-password",
            })
            assert registered.status_code == 200
            number = registered.json()["account"]["account_number"]
            payload = {"account_number": number, "password": "incorrect-password"}
            for _ in range(api.AUTH_MAX_ATTEMPTS):
                response = await client.post("/auth/login", json=payload)
                assert response.status_code == 401
            blocked = await client.post("/auth/login", json=payload)
            assert blocked.status_code == 429

            async with aiosqlite.connect(db_path) as con:
                cur = await con.execute("SELECT blocked_until FROM auth_attempts")
                rows = await cur.fetchall()
            assert len(rows) == 1
            assert rows[0][0] is not None

    run(scenario())


def test_message_edit_delete_forward_and_reactions(tmp_path, monkeypatch):
    async def scenario():
        db_path = tmp_path / "krutogram-message-actions.db"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        await api._ensure_schema()
        async with aiosqlite.connect(db_path) as con:
            await con.executemany(
                "INSERT INTO users(user_id, username, display_name) VALUES (?, ?, ?)",
                [(201, "alice_actions", "Alice"), (202, "bob_actions", "Bob"),
                 (203, "carol_actions", "Carol")],
            )
            await con.executemany(
                "INSERT INTO app_link_codes(code, user_id, expires_at, used) VALUES (?, ?, ?, 0)",
                [("20102010", 201, 4_000_000_000), ("20202020", 202, 4_000_000_000),
                 ("20302030", 203, 4_000_000_000)],
            )
            await con.commit()

        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def register(code, prefix):
                response = await client.post("/auth/register", json={
                    "country_calling_code": prefix, "code": code,
                    "password": "secure-test-password",
                })
                assert response.status_code == 200
                return response.json()

            alice = await register("20102010", "+44")
            bob = await register("20202020", "+1")
            carol = await register("20302030", "+81")
            ah = {"Authorization": f"Bearer {alice['access_token']}"}
            bh = {"Authorization": f"Bearer {bob['access_token']}"}
            ch = {"Authorization": f"Bearer {carol['access_token']}"}

            async def open_chat(headers, peer_number):
                response = await client.post("/chats", headers=headers,
                                             json={"peer_account_number": peer_number})
                assert response.status_code == 200
                return response.json()["chat"]["id"]

            first_chat = await open_chat(ah, bob["account"]["account_number"])
            second_chat = await open_chat(ah, carol["account"]["account_number"])
            sent = await client.post(f"/chats/{first_chat}/messages", headers=ah,
                                     json={"body": "original"})
            assert sent.status_code == 200
            message_id = sent.json()["message"]["id"]

            delivered = await client.post(
                f"/chats/{first_chat}/messages/{message_id}/delivered", headers=bh,
            )
            assert delivered.status_code == 200
            receipt_before_read = await client.get(
                f"/chats/{first_chat}/messages/{message_id}/receipts", headers=ah,
            )
            assert receipt_before_read.status_code == 200
            assert receipt_before_read.json()["receipts"][0]["delivered_at"] is not None
            read = await client.post(f"/chats/{first_chat}/read", headers=bh)
            assert read.status_code == 200
            receipt_after_read = await client.get(
                f"/chats/{first_chat}/messages/{message_id}/receipts", headers=ah,
            )
            assert receipt_after_read.json()["receipts"][0]["read_at"] is not None

            edited = await client.patch(f"/chats/{first_chat}/messages/{message_id}",
                                        headers=ah, json={"body": "updated"})
            assert edited.status_code == 200
            forbidden_edit = await client.patch(
                f"/chats/{first_chat}/messages/{message_id}",
                headers=bh, json={"body": "not yours"},
            )
            assert forbidden_edit.status_code == 404

            reacted = await client.post(
                f"/chats/{first_chat}/messages/{message_id}/reactions",
                headers=bh, json={"reaction": "👍"},
            )
            assert reacted.status_code == 200
            counts = await client.get(
                f"/chats/{first_chat}/messages/{message_id}/reactions", headers=ah,
            )
            assert counts.json()["reactions"] == [{"reaction": "👍", "count": 1}]

            forwarded = await client.post(
                f"/chats/{first_chat}/messages/{message_id}/forward",
                headers=ah, json={"target_chat_id": second_chat},
            )
            assert forwarded.status_code == 200
            target_history = await client.get(
                f"/chats/{second_chat}/messages", headers=ch,
            )
            assert target_history.status_code == 200
            assert target_history.json()["messages"][0]["forwarded"] is True

            deleted = await client.delete(
                f"/chats/{first_chat}/messages/{message_id}", headers=ah,
            )
            assert deleted.status_code == 200
            history = await client.get(f"/chats/{first_chat}/messages", headers=ah)
            assert history.json()["messages"] == []

    run(scenario())


def test_websocket_hub_only_sends_to_current_chat_members(tmp_path, monkeypatch):
    class FakeSocket:
        def __init__(self):
            self.events = []
            self.closed = []

        async def accept(self):
            return None

        async def send_json(self, event):
            self.events.append(event)

        async def close(self, code=1000):
            self.closed.append(code)

    async def scenario():
        db_path = tmp_path / "krutogram-socket-hub.db"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        await api._ensure_schema()
        async with aiosqlite.connect(db_path) as con:
            await con.execute(
                "INSERT INTO chats(id, chat_type, title, created_at) VALUES (?, 'private', '', 1)",
                ("socket-chat",),
            )
            await con.execute(
                "INSERT INTO chat_members(chat_id, user_id, joined_at) VALUES (?, ?, 1)",
                ("socket-chat", 301),
            )
            await con.commit()

        member_socket = FakeSocket()
        removed_socket = FakeSocket()
        await api.chat_socket_hub.connect("socket-chat", member_socket, 301)
        await api.chat_socket_hub.connect("socket-chat", removed_socket, 302)
        await api.chat_socket_hub.publish("socket-chat", {"type": "message.new"})

        assert member_socket.events == [{"type": "message.new"}]
        assert removed_socket.events == []
        assert removed_socket.closed == [4404]
        api.chat_socket_hub.disconnect("socket-chat", member_socket)

    run(scenario())

def test_chat_attachment_upload_download_and_membership(tmp_path, monkeypatch):
    async def scenario():
        db_path = tmp_path / "krutogram-attachments.db"
        media_dir = tmp_path / "media"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        monkeypatch.setenv("KRUTOGRAM_MEDIA_DIR", str(media_dir))
        await api._ensure_schema()
        async with aiosqlite.connect(db_path) as con:
            await con.executemany(
                "INSERT INTO users(user_id, username, display_name) VALUES (?, ?, ?)",
                [(301, "alice_media", "Alice"), (302, "bob_media", "Bob"),
                 (303, "eve_media", "Eve")],
            )
            await con.executemany(
                "INSERT INTO app_link_codes(code, user_id, expires_at, used) VALUES (?, ?, ?, 0)",
                [("30103010", 301, 4_000_000_000), ("30203020", 302, 4_000_000_000),
                 ("30303030", 303, 4_000_000_000)],
            )
            await con.commit()

        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def register(code):
                response = await client.post("/auth/register", json={
                    "country_calling_code": "+44",
                    "code": code,
                    "password": "secure-test-password",
                })
                assert response.status_code == 200
                return response.json()

            alice = await register("30103010")
            bob = await register("30203020")
            eve = await register("30303030")
            ah = {"Authorization": f"Bearer {alice['access_token']}"}
            bh = {"Authorization": f"Bearer {bob['access_token']}"}
            eh = {"Authorization": f"Bearer {eve['access_token']}"}

            chat_response = await client.post(
                "/chats", headers=ah,
                json={"peer_account_number": bob["account"]["account_number"]},
            )
            assert chat_response.status_code == 200
            chat_id = chat_response.json()["chat"]["id"]

            png = b"\x89PNG\r\n\x1a\n" + b"minimal-test-image"
            uploaded = await client.post(
                f"/chats/{chat_id}/attachments",
                headers=ah,
                data={"caption": "test image"},
                files={"file": ("photo.png", png, "image/png")},
            )
            assert uploaded.status_code == 200
            payload = uploaded.json()
            attachment = payload["attachment"]
            assert attachment["name"] == "photo.png"
            assert attachment["media_type"] == "image/png"
            assert attachment["size_bytes"] == len(png)

            history = await client.get(f"/chats/{chat_id}/messages", headers=bh)
            assert history.status_code == 200
            message = history.json()["messages"][0]
            assert message["body"] == "test image"
            assert message["attachment"]["id"] == attachment["id"]

            downloaded = await client.get(
                f"/chats/{chat_id}/attachments/{attachment['id']}", headers=bh,
            )
            assert downloaded.status_code == 200
            assert downloaded.content == png
            assert downloaded.headers["x-content-type-options"] == "nosniff"

            forbidden = await client.get(
                f"/chats/{chat_id}/attachments/{attachment['id']}", headers=eh,
            )
            assert forbidden.status_code == 404

            rejected = await client.post(
                f"/chats/{chat_id}/attachments",
                headers=ah,
                files={"file": ("payload.exe", b"MZ-not-an-image", "application/octet-stream")},
            )
            assert rejected.status_code == 415

    run(scenario())

def test_stars_gram_gifts_and_nft_ownership(tmp_path, monkeypatch):
    async def scenario():
        import hashlib
        import time

        db_path = tmp_path / "krutogram-economy.db"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        monkeypatch.setenv("KRUTOGRAM_ADMIN_KEY", "test-admin-key")
        await api._ensure_schema()
        now = int(time.time())
        token_a, token_b = "economy-test-token-a", "economy-test-token-b"
        number_a, number_b = "+447700900001", "+819012345678"
        async with aiosqlite.connect(db_path) as con:
            await con.executemany(
                "INSERT INTO users(user_id, username, display_name, account_number) VALUES (?, ?, ?, ?)",
                [(701, "wallet_a", "Wallet A", number_a),
                 (702, "wallet_b", "Wallet B", number_b)],
            )
            await con.executemany("""
                INSERT INTO app_sessions(id, user_id, token_hash, created_at, expires_at, device_label)
                VALUES (?, ?, ?, ?, ?, ?)
            """, [
                ("session-a", 701, hashlib.sha256(token_a.encode()).hexdigest(), now, now + 3600, "test A"),
                ("session-b", 702, hashlib.sha256(token_b.encode()).hexdigest(), now, now + 3600, "test B"),
            ])
            await con.commit()

        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers_a = {"Authorization": f"Bearer {token_a}"}
            headers_b = {"Authorization": f"Bearer {token_b}"}
            unauthorized = await client.post("/admin/economy/grant", json={
                "account_number": number_a, "currency": "STARS", "amount": 1,
            })
            assert unauthorized.status_code == 403

            grant_stars = await client.post("/admin/economy/grant", headers={
                "X-Krutogram-Admin-Key": "test-admin-key",
            }, json={"account_number": number_a, "currency": "STARS", "amount": 100})
            assert grant_stars.status_code == 200
            grant_gram = await client.post("/admin/economy/grant", headers={
                "X-Krutogram-Admin-Key": "test-admin-key",
            }, json={"account_number": number_a, "currency": "GRAM", "amount": 500})
            assert grant_gram.status_code == 200

            transfer = await client.post("/wallet/transfer", headers=headers_a, json={
                "recipient_account_number": number_b, "currency": "STARS", "amount": 30,
            })
            assert transfer.status_code == 200
            wallet_a = (await client.get("/wallet", headers=headers_a)).json()["balances"]
            wallet_b = (await client.get("/wallet", headers=headers_b)).json()["balances"]
            assert wallet_a == {"STARS": 70, "GRAM": 500}
            assert wallet_b == {"STARS": 30, "GRAM": 0}

            catalogue = await client.get("/gifts/catalog")
            assert catalogue.status_code == 200
            assert any(item["id"] == "tulip" for item in catalogue.json()["gifts"])
            sent_gift = await client.post("/gifts/send", headers=headers_b, json={
                "recipient_account_number": number_a,
                "gift_type": "tulip",
                "message": "Привет!",
            })
            assert sent_gift.status_code == 200
            assert sent_gift.json()["balances"]["STARS"] == 15
            gift_history = await client.get("/gifts", headers=headers_a)
            assert gift_history.status_code == 200
            assert gift_history.json()["gifts"][0]["received"] is True

            minted = await client.post("/admin/nfts/mint", headers={
                "X-Krutogram-Admin-Key": "test-admin-key",
            }, json={
                "account_number": number_a,
                "name": "Genesis Badge",
                "description": "First test collectible",
                "rarity": "legendary",
            })
            assert minted.status_code == 200
            nft_id = minted.json()["nft"]["id"]
            owned_a = await client.get("/nfts", headers=headers_a)
            assert len(owned_a.json()["nfts"]) == 1
            moved = await client.post(f"/nfts/{nft_id}/transfer", headers=headers_a, json={
                "recipient_account_number": number_b,
            })
            assert moved.status_code == 200
            assert (await client.get("/nfts", headers=headers_a)).json()["nfts"] == []
            owned_b = await client.get("/nfts", headers=headers_b)
            assert owned_b.json()["nfts"][0]["id"] == nft_id

    run(scenario())



def test_stars_wallet_gifts_chat_messages_and_collectible_transfer(tmp_path, monkeypatch):
    async def scenario():
        db_path = tmp_path / "krutogram-economy.db"
        monkeypatch.setattr(api, "DB_PATH", db_path)
        await api._ensure_schema()
        async with aiosqlite.connect(db_path) as con:
            await con.executemany(
                "INSERT INTO users(user_id, username, display_name) VALUES (?, ?, ?)",
                [(501, "economy_alice", "Alice"), (502, "economy_bob", "Bob")],
            )
            await con.executemany(
                "INSERT INTO app_link_codes(code, user_id, expires_at, used) VALUES (?, ?, ?, 0)",
                [("50105010", 501, 4_000_000_000), ("50205020", 502, 4_000_000_000)],
            )
            await con.commit()

        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def register(code):
                response = await client.post("/auth/register", json={
                    "country_calling_code": "+44", "code": code,
                    "password": "secure-economy-password",
                })
                assert response.status_code == 200
                return response.json()

            alice, bob = await register("50105010"), await register("50205020")
            ah = {"Authorization": f"Bearer {alice['access_token']}"}
            bh = {"Authorization": f"Bearer {bob['access_token']}"}
            chat_response = await client.post(
                "/chats", headers=ah,
                json={"peer_account_number": bob["account"]["account_number"]},
            )
            assert chat_response.status_code == 200
            chat_id = chat_response.json()["chat"]["id"]

            wallet = await client.get("/wallet", headers=ah)
            assert wallet.status_code == 200
            assert wallet.json()["currency"] == "STARS"
            assert wallet.json()["balance"] == 500

            catalogue = await client.get("/gifts/catalog")
            assert catalogue.status_code == 200
            paper = next(item for item in catalogue.json()["gifts"]
                         if item["gift_id"] == "paper_crane")
            assert paper["stars_price"] == 25 and paper["collectible"] is True

            sent = await client.post(
                f"/chats/{chat_id}/gifts", headers=ah,
                json={"gift_id": "paper_crane", "message": "Для тебя"},
            )
            assert sent.status_code == 200
            payload = sent.json()
            assert payload["balance"] == 475
            instance_id = payload["message"]["gift"]["instance_id"]

            history = await client.get(f"/chats/{chat_id}/messages", headers=bh)
            assert history.status_code == 200
            gift_message = history.json()["messages"][-1]
            assert gift_message["gift"]["instance_id"] == instance_id
            assert gift_message["gift"]["name"] == "Бумажный журавлик"

            inventory = await client.get("/collectibles", headers=bh)
            assert inventory.status_code == 200
            assert inventory.json()["collectibles"][0]["instance_id"] == instance_id

            transferred = await client.post(
                f"/collectibles/{instance_id}/transfer", headers=bh,
                json={"recipient_account_number": alice["account"]["account_number"]},
            )
            assert transferred.status_code == 200
            assert transferred.json()["to_user_id"] == 501

            alice_inventory = await client.get("/collectibles", headers=ah)
            bob_inventory = await client.get("/collectibles", headers=bh)
            assert alice_inventory.json()["collectibles"][0]["instance_id"] == instance_id
            assert bob_inventory.json()["collectibles"] == []

            ledger = await client.get("/wallet", headers=ah)
            assert ledger.json()["balance"] == 475
            assert any(item["reason"] == "gift_sent" and item["delta"] == -25
                       for item in ledger.json()["history"])

            too_expensive = await client.post(
                f"/chats/{chat_id}/gifts", headers=ah,
                json={"gift_id": "golden_comet"},
            )
            assert too_expensive.status_code == 409
            unchanged = await client.get("/wallet", headers=ah)
            assert unchanged.json()["balance"] == 475

    run(scenario())
