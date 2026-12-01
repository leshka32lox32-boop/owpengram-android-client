# Krutogram API backend

This is the first independent FastAPI backend milestone for the Android client.

## Included

- Complete country/calling-code catalogue from phonenumbers and pycountry.
- Server-generated virtual account numbers: selected international calling code plus 10 cryptographically random digits.
- Unique database index and collision retry.
- Telegram bot one-time link-code registration against the existing app_link_codes table.
- Password hashing compatible with the existing PBKDF2-HMAC-SHA256 format.
- Opaque bearer tokens; only SHA-256 token hashes are stored.
- 30-day sessions, /auth/me, logout, session listing and per-device revocation.
- Premium entitlement is returned as enabled for every account.
- Authenticated private-chat creation, chat listing, message history, message sending and read timestamps.
- Group creation, member listing, adding/removing members, group rename and leave operations with owner/admin authorization.
- Message editing/deletion by the author, forwarding between chats, and add/remove/list reaction APIs.
- Authenticated WebSocket chat connections with live message, edit, delete, reaction, delivery and read events.
- Per-recipient delivered/read timestamps, plus Android client methods to acknowledge delivery and retrieve receipts.
- Android OkHttp WebSocket client methods to connect/disconnect per chat; sockets close when the local session is cleared.
- Every chat and message endpoint checks authenticated membership; message bodies are limited to 4,096 characters.
- No KR-number namespace, KR coins, casino, betting or gambling features.

## Existing Termux database compatibility

The API uses data/krutogram.db beside the existing bot project by default. It adds account_number, country_calling_code and app_password_hash columns to the existing users table and creates app_sessions. It does not delete the legacy kruto_number column or rewrite existing records.

Existing app users with an old password but no new account number can migrate by requesting a fresh Telegram /link code, selecting a country code, and entering their existing app password. Their existing password hash is retained. New app users set a password during registration.

The old Telegram bot /link reply still needs to be changed to show only the one-time code and explain that the account number is assigned in the app. Do not display the old KR identifier.

## Install and run

From the existing Termux project root:

    python -m pip install -r backend/requirements.txt
    python -m uvicorn backend.server:app --host 127.0.0.1 --port 8000

Keep the bot and API pointed at the same data/krutogram.db. For access from another device, bind to the intended network interface only behind HTTPS; do not expose plain HTTP publicly.\n\nFor backend tests, install the development requirements and run:\n\n    python -m pip install -r backend/requirements-dev.txt\n    python -m pytest backend/tests

## Current scope boundary

The backend now has private-chat/message APIs, initial group management, and basic message actions/reactions in addition to identity and sessions. It is not yet connected to Telegram's inherited MTProto controllers or Android chat screens. Channels, durable offline event queues, multi-worker WebSocket fanout, media, push notifications, calls, contacts, gifts, Stars, Gram and admin operations remain unimplemented. Backend tests have not been executed in this environment. No APK or Android device test is claimed.
