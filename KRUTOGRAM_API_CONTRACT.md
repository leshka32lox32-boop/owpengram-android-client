## Account number format (current product rule)

Krutogram does **not** use a `KR-` prefix or a special KR-number namespace. Each account receives a synthetic, globally unique account number made from a selected country's international calling code (for example `+44`) followed by randomly generated digits. The number is generated and reserved by the Krutogram server during registration; the client must never invent it locally. Use a complete country/calling-code selector, validate that the prefix is an officially assigned international calling code, and enforce uniqueness with a database constraint plus collision retry. Keep the complete number in international form (leading `+`, then digits; at most 15 digits after `+`). These are **Krutogram account IDs only**: they are not real telephone subscriptions, cannot receive SMS or calls, and must never trigger telecom verification or contact-number ownership assumptions. The Telegram bot may issue the one-time account-link code, but the server generates the final account number.

# Krutogram Android API integration

This document describes the independent Krutogram API. The FastAPI backend under `backend/server.py` now implements the country catalogue, virtual account registration/login, opaque bearer sessions and session management. The Android login UI is connected to these identity routes. Messaging UI integration remains a separate unfinished milestone.

## API routes and implementation status

### Health

`GET /health`

Expected response: `{"status":"ok","service":"krutogram"}`.

### Country and calling-code catalogue

`GET /meta/countries` is implemented in the FastAPI backend. The Android registration UI loads the server catalogue and presents a country picker; it does not hardcode a short list. Each country entry contains `iso2`, `name`, and `calling_code` (for example `+44`). This is a virtual account identifier only: it does not activate a SIM, receive SMS, or represent ownership of a real telephone number.

Required response shape:
```json
{
  "success": true,
  "countries": [
    {"iso2": "GB", "name": "United Kingdom", "calling_code": "+44"},
    {"iso2": "US", "name": "United States", "calling_code": "+1"}
  ]
}
```
The sample is illustrative, not the complete list. The production response must contain every supported country/territory and be kept current.

### First-time app registration

`POST /auth/register`

JSON request:
```json
{
  "country_calling_code": "+44",
  "code": "8-digit-code-from-bot",
  "password": "at-least-8-characters",
  "device_label": "Android device"
}
```

The one-time link code is issued by the Telegram bot's link flow, is tied to the user who requested it, expires after five minutes, and is marked used after successful registration. The client sends the selected international calling code and an optional device label; the server generates the final virtual account number and creates a 30-day session.

Success response:
```json
{
  "success": true,
  "message": "Аккаунт зарегистрирован",
  "account": {
    "account_number": "+441234567890",
    "display_name": "..."
  },
  "access_token": "opaque-random-token",
  "token_type": "Bearer",
  "session_id": "opaque-session-id",
  "expires_at": "UTC ISO-8601 timestamp"
}
```

### Subsequent login

`POST /auth/login`

JSON request:
```json
{
  "account_number": "INTERNATIONAL-ACCOUNT-NUMBER",
  "password": "...",
  "device_label": "Android device"
}
```

Success response has the same account and session-token fields as registration.

## Android implementation added

`TMessagesProj/src/main/java/org/telegram/messenger/krutogram/KrutogramApiClient.java` is a native Java HTTP client for the health, country-catalogue, registration and login routes. It:
- performs requests off the UI thread and delivers callbacks on the main thread;
- validates virtual international account numbers and selected calling codes;
- loads the country/calling-code catalogue through `getCountries()`;
- supports a configurable API base URL;
- permits plain HTTP only for loopback development (`127.0.0.1` / `localhost`); remote servers must use HTTPS;
- does not persist passwords or log credentials.

Default base URL is `http://127.0.0.1:8000`, suitable only when the API server is running on the same Android device. Configure a remote HTTPS URL through `setBaseUrl()` before using a hosted backend.

## Stars, Gram, gifts and collectibles (test implementation)

Stars and Gram are separate server-authoritative virtual balances. They have no cash value and cannot be purchased, redeemed or withdrawn in this test milestone. New Krutogram accounts receive one-time test grants of 500 Stars and 1,000 Gram. Every grant, gift charge and transfer is written to an append-only currency ledger.

- `GET /wallet` — Stars and Gram balances plus the latest 50 combined ledger entries.
- `POST /wallet/transfer` — atomically transfer Stars or Gram to another Krutogram account.
- `GET /gifts/catalog` — active gift catalogue and Stars prices.
- `GET /gifts/history` — gifts sent and received by the current account.
- `GET /collectibles` — collectible gifts currently owned by the account.
- `POST /chats/{chat_id}/gifts` — spend Stars and deliver a gift as a chat message. For group chats, include `recipient_account_number`.
- `POST /collectibles/{instance_id}/transfer` — transfer an owned collectible to another account.
- `GET /collectibles/{instance_id}/history` — inspect recorded ownership transfers.

Currency transfers use a single SQLite write transaction and reject self-transfers, unknown recipients, unsupported currencies and insufficient balances. Gift delivery, Stars deduction, ownership assignment, chat message creation and the ledger entry are committed in one database transaction. Chat history includes a structured `gift` object.

Collectibles are server-owned database records with rarity, owner and transfer history. They behave as in-app NFT-style items for this test build, but are not blockchain tokens and do not claim on-chain ownership.

The Android test hub is available from the Krutogram login screen after successful login. It can display balances and transaction history, transfer Stars/Gram, browse and send gifts through a private chat, view gift history, transfer collectibles, and create/open REST-backed test chats. The Android API client exposes these operations natively.

There is no KR coin wallet and no casino/gambling feature.

## Remaining backend and integration work

The identity/session backend is implemented in `backend/server.py`, but it still needs deployment and runtime verification in the user's Termux environment. Refresh-token rotation is not implemented. The chat, message, group, reaction and receipt APIs exist as backend endpoints, but the Android chat UI is not connected to them. Media transfer, push notifications and production hosting/HTTPS configuration remain future work.

The current app's inherited Telegram MTProto messaging engine cannot consume this REST API. The Android client needs a separate REST/WebSocket messaging layer or a genuinely MTProto-compatible Krutogram server.

## Important

The native `KrutogramLoginView` is wired into `LoginActivity` for normal login mode. It supports login, bot-code registration, server-backed country selection, saved-session validation, logout and listing/revoking other device sessions. Successful identity authentication does not yet open the messenger because the inherited chat list and message UI still use Telegram MTProto. The Android app has not yet been device-runtime-tested.


## Product decision: no coin economy

Krutogram will not have KR coins or a coin wallet. The existing backend source currently includes a legacy `coins` field in its account response; that is inherited backend behavior, not a product requirement. The Android client no longer models or displays a coin balance. The backend should remove or deprecate the field when its source is next updated.

The product supports gifts, collectible/NFT-style items, Stars and Gram as distinct systems. In the current test milestone, both currencies are virtual, have no cash value and support account-to-account transfers; Stars also pay for gifts. New accounts receive 500 test Stars and 1,000 test Gram. Future issuance and spending rules remain subject to product decisions. Neither Stars nor Gram is a KR coin wallet. Gift/NFT issuance, ownership and transfers must be server-authoritative and auditable.

## Product decision: Premium for everyone

Every Krutogram account receives the full Premium feature set for free by default. There are no paid Premium subscriptions, payment gates, subscription expirations or paid-only Premium tiers. The server should expose Premium as an always-enabled entitlement for all accounts, while still allowing the owner to manage feature flags for maintenance or safety without charging users.

## Hosting note

A self-hosted API running on the owner's phone can serve as the initial host, but it is available only while the phone, network and server process remain reachable. Use persistent backups and avoid storing irreplaceable collectible ownership solely in volatile app state. A stable always-on host can be considered later without changing the client-facing API.


## Session response contract (implemented backend)

The FastAPI backend issues sessions through `backend/server.py`. The Android API client stores the opaque token securely and uses it for protected routes. successful `/auth/register` and `/auth/login` responses. The backend should add a top-level `access_token` field (preferred; `session_token` is accepted for transition compatibility) and return it only after successful credential verification. The token must be cryptographically random, scoped to one device/session, expire, and be revocable. Store only a secure hash of the token server-side. Never put the token in the `account` profile object or logs.

Authenticated non-public API requests from the Android client automatically send `Authorization: Bearer <token>` when one has been issued. `/health`, `/auth/login` and `/auth/register` are deliberately excluded. `clearLocalSession()` clears the token on this device only; it does not revoke the server-side session. A server logout/revoke endpoint is still required.

The client-side token handling is preparatory. Until the backend implements and tests token issuance and authenticated endpoints, `Account.hasSession` will be false and authenticated messaging is not available.


## Android session token storage hardening

On Android API 23 and newer, the client encrypts opaque session tokens with AES-GCM using a non-exportable key held by Android Keystore. SharedPreferences stores only the ciphertext and IV. If encryption or decryption fails, the client will not send the unreadable persisted token. On API 21-22, a token is held in process memory only and is not persisted. The client also removes the legacy plaintext token preference during startup. This protects local-at-rest storage; it does not replace HTTPS, server-side token hashing, expiry, rotation or revocation.


## Server-side session implementation (new backend module)

The following table and routes are implemented in the separate FastAPI backend.

### Session storage

The backend creates and migrates an `app_sessions` table in the same SQLite database as the Krutogram users:

- `id`: opaque text session identifier (UUID hex)
- `user_id`: foreign key/reference to the existing users row
- `token_hash`: unique SHA-256 digest of a cryptographically random opaque token; never store the raw token
- `created_at`: UTC timestamp
- `expires_at`: UTC timestamp
- `revoked_at`: nullable UTC timestamp
- `device_label`: optional bounded descriptive label, never trusted for authorization

Create indexes on `token_hash`, `user_id`, and `expires_at`. The current implementation generates the token with Python's `secrets.token_urlsafe(48)`. Return the raw token exactly once, only in the successful TLS response. Compare token digests using constant-time comparison where application-level comparisons are required. Never log Authorization headers or raw tokens.

### Authentication lifecycle

Both successful `POST /auth/register` and `POST /auth/login` must create a new device session and return:

```json
{
  "success": true,
  "message": "Вход выполнен",
  "account": {
    "account_number": "INTERNATIONAL-ACCOUNT-NUMBER",
    "display_name": "..."
  },
  "access_token": "opaque-random-token",
  "token_type": "Bearer",
  "session_id": "opaque-session-id",
  "expires_at": "UTC ISO-8601 timestamp"
}
```

The existing account object must not contain the token. Registration must remain atomic with consuming the one-time bot code and setting the password. Login must issue a token only after the existing PBKDF2 password verification succeeds. The implemented lifetime is 30 days; requests do not silently extend expiry.

### Protected routes

- `GET /auth/me`: return the authenticated account profile.
- `POST /auth/logout`: revoke only the current session.
- `GET /auth/sessions`: list the current account's active sessions without token material.
- `DELETE /auth/sessions/{session_id}`: revoke an active session belonging to the authenticated account. The Android UI offers revocation for other devices and leaves the current device's session alone.

A shared FastAPI dependency must parse `Authorization: Bearer`, hash the presented token, and accept it only if a matching row exists, is not revoked, and has not expired. All future chats, messages, media, gifts, Stars and Gram endpoints must use that dependency. Return 401 for missing, invalid, expired or revoked sessions. Do not trust a user_id supplied in request JSON to select the acting account.

Logout must revoke server-side first; the Android client should clear its local token after the server confirms success (and may offer a local-only clear if the server is unreachable, clearly indicating that remote revocation could not be confirmed).

### Android client response shapes

The native `KrutogramApiClient` now exposes methods for the session lifecycle:

- `getCurrentAccount()` calls `GET /auth/me`.
- `getSessions()` calls `GET /auth/sessions`.
- `revokeSession(session_id)` calls `DELETE /auth/sessions/{session_id}`.
- `logout()` calls `POST /auth/logout` and clears the local token only after a successful server confirmation.

Use these response envelopes so the Java client can validate responses consistently:

`GET /auth/me`:
```json
{
  "success": true,
  "account": {
    "account_number": "INTERNATIONAL-ACCOUNT-NUMBER",
    "display_name": "..."
  }
}
```

`GET /auth/sessions`:
```json
{
  "success": true,
  "sessions": [
    {
      "id": "opaque-session-id",
      "created_at": "UTC ISO-8601 timestamp",
      "expires_at": "UTC ISO-8601 timestamp",
      "current": true,
      "device_label": "Android"
    }
  ]
}
```

`POST /auth/logout` and `DELETE /auth/sessions/{session_id}`:
```json
{
  "success": true,
  "message": "Сессия отозвана"
}
```

Never include raw tokens, token hashes, passwords, or secrets in session-list responses. The server must authorize session revocation against the authenticated account; the Android client validates the session ID format only as input hygiene, not as an authorization check.

### Security and operational requirements

- Deploy public API only behind HTTPS; do not enable wildcard CORS for a native Android-only API without a concrete web-client requirement.
- Persistent login and registration throttling is implemented: eight failed attempts per 15-minute window followed by a 15-minute lockout. Login failures use a generic account/password message.
- Keep password hashing parameters explicit and versioned so they can be upgraded.
- Use SQLite transactions for session creation, code consumption and revocation.
- Provide a database backup/migration before deploying the new table.
- Never put bot tokens, signing credentials, database files or session secrets in the Android repository or APK.

### Integration test acceptance criteria

1. Correct credentials create a session and return a token once.
2. Wrong credentials create no session.
3. Missing, malformed, revoked and expired tokens all receive 401.
4. A valid token resolves the correct account even if the request body contains another user's identifier.
5. Logging out revokes that token immediately; a second device/session for the same account remains active.
6. A user can revoke one of their own other sessions, but cannot revoke another account's session.
7. Raw tokens do not appear in database rows, application logs or error messages.
8. The Android client can authenticate, restart, decrypt its stored token on supported devices, call `/auth/me`, and log out.



## Virtual international account-number rules

- Account number format: selected E.164-style country calling code plus a server-generated random numeric suffix (example only: `+44` + random digits).
- The full account number is unique globally within Krutogram. Enforce a database unique constraint; on collision, generate a new suffix and retry safely.
- Country calling codes come from a maintained complete country/territory catalogue, not a client-side hand-written subset. The country catalogue is data, not proof of phone ownership.
- No SIM, carrier, SMS delivery, phone verification or real-number ownership is implied. Never send SMS or claim that the virtual number can receive calls.
- Keep the chosen country/calling code and generated account number immutable after issuance unless an audited account-number-change flow is explicitly implemented.
- Login uses the complete generated `account_number` and password.
- The `account_number` field is required in account profiles and login requests. Never use a `KR-` prefix or a separate KR identifier namespace.


## Account number standard (current product decision)

- Every account receives a server-generated, globally unique account number in international display format: `+<country calling code><random digits>`.
- The user chooses a country from the complete supported international calling-code list during registration. Do not limit the choice to a single country.
- The random subscriber digits are generated by the server using a cryptographically secure random generator; the client must never invent, reserve or alter them.
- The number is an internal Krutogram account identifier only. It is **not** a real carrier number, does not require a SIM/eSIM, SMS delivery, phone ownership or Telegram account, and must never be used to call or message a real phone.
- Enforce uniqueness in the database with a unique constraint and retry generation on collision. Return the assigned `account_number` after successful registration; login uses that exact number plus the account password.
- Store the selected `country_calling_code` and generated `account_number` as separate server fields. Keep the calling-code catalogue versioned and sourced from an authoritative international numbering list; country labels/flags are display metadata, not identity.
- Do not call these identifiers “KR numbers” or “KR identifiers”. The account number is simply the Krutogram number.


### Registration request/response summary

Registration sends the selected `country_calling_code`, one-time bot-issued `code`, and password. The server generates and returns `account_number`. Login sends `account_number` and password. The Android client must not accept a client-supplied random suffix.


## Private messaging API milestone

The backend now exposes an initial authenticated private-chat API. All routes require the existing Bearer session and enforce chat membership.

- `POST /chats` with `{"peer_account_number":"+..." }` creates or returns the existing one-to-one chat with that account.
- `GET /chats` lists the authenticated account's chats and latest text preview.
- `GET /chats/{chat_id}/messages?limit=50&before=<unix_timestamp>` returns up to 100 messages in chronological order.
- `POST /chats/{chat_id}/messages` with `{"body":"..." }` sends a text message (1–4096 characters).
- `POST /chats/{chat_id}/read` records the member's latest read timestamp.

New SQLite tables: `chats`, `chat_members`, and `messages`. Chat membership is checked server-side for reads and writes. These routes are a backend milestone only: Android's Telegram chat UI and MTProto data controllers are not yet connected to them. There is no WebSocket/live delivery, offline sync, attachments, group/channel API, edit/delete/forward/reaction API, or push notification integration yet.


## Group chat API milestone

All routes below require a valid Bearer session. Membership and owner/admin permissions are enforced by the backend.

- `POST /groups` with `{"title":"Group","member_account_numbers":["+..."]}` creates a group; the creator becomes owner.
- `GET /groups/{chat_id}/members` lists visible members and their roles.
- `POST /groups/{chat_id}/members` with `{"member_account_numbers":["+..."]}` adds members (owner/admin only).
- `PATCH /groups/{chat_id}` with `{"title":"New title"}` renames a group (owner/admin only).
- `DELETE /groups/{chat_id}/members/{account_number}` removes a non-owner member (owner/admin only).
- `POST /groups/{chat_id}/leave` lets a non-owner member leave.

The existing `chats`, `chat_members`, and `messages` tables back groups; `chat_members.role` is added through a safe additive migration. The group creator receives the `owner` role. This is an initial group milestone: admin promotion/demotion, owner transfer, invite links, channels, group permissions, and Android screen wiring are not included yet.


## Message actions and reactions API milestone

All routes require an authenticated Bearer session and membership in the relevant chat.

- `PATCH /chats/{chat_id}/messages/{message_id}` with `{"body":"edited text"}` edits a message authored by the current account.
- `DELETE /chats/{chat_id}/messages/{message_id}` soft-deletes a message authored by the current account.
- `POST /chats/{chat_id}/messages/{message_id}/forward` with `{"target_chat_id":"..."}` forwards the message to another chat the current account belongs to.
- `POST /chats/{chat_id}/messages/{message_id}/reactions` with `{"reaction":"👍"}` adds a reaction; duplicate user/reaction pairs are ignored.
- `DELETE /chats/{chat_id}/messages/{message_id}/reactions/{reaction}` removes the current account's reaction.
- `GET /chats/{chat_id}/messages/{message_id}/reactions` returns reaction counts.
- Message history includes `edited_at`, `forwarded`, and `forwarded_from_id` metadata.

New SQLite table: `message_reactions`; `messages.forwarded_from_id` is added with an additive migration. Editing and deletion are author-only. Forwarding checks membership in both source and destination chats. This is not yet live-sync: other devices see changes when they reload history. Delivery/read receipts are not yet broadcast to other participants.


## WebSocket live chat events

Connect to `/ws/chats/{chat_id}?token=<bearer-session-token>` using `ws://` for local development or, in production, `wss://` behind HTTPS. The connection is accepted only for a valid, unexpired session and a current chat member. The server sends a `{"type":"connected","chat_id":"..."}` event after connection. Clients may send short text ping frames to keep the connection alive.

Server event types:
- `message.new`: a message was sent or forwarded; includes a `message` object.
- `message.edited`: a message was edited; includes updated message fields.
- `message.deleted`: a message was soft-deleted; includes `message_id` and `chat_id`.
- `message.reactions`: reaction totals changed; includes `message_id` and reaction counts.
- `chat.read`: a member updated their read timestamp; includes `user_id` and `read_at`.

This first implementation uses an in-process connection hub. It supports a single backend process; multiple workers/instances need a shared pub/sub broker. There is no durable event queue: clients must reload message history after reconnecting. Since the session token is supplied in the query string for compatibility with basic WebSocket clients, use TLS in production and ensure reverse-proxy access logs redact query strings. The Android client UI has not yet been wired to this socket.


Android client note: `KrutogramApiClient.connectChatSocket(chatId, listener)` opens a chat event stream, `disconnectChatSocket(chatId)` closes one stream, and `disconnectAllChatSockets()` closes all streams. The client uses OkHttp WebSocket with periodic ping frames. It delivers parsed JSON events to the listener on the main thread. It does not yet update Telegram's inherited message list automatically; the UI must consume these event types and reload history after reconnect.


## Delivery and read receipts

The backend stores one receipt row per message recipient. New messages and forwarded messages initialize recipient receipts.

- `POST /chats/{chat_id}/messages/{message_id}/delivered` marks the authenticated recipient's message as delivered. Repeated calls preserve the first delivery timestamp.
- `POST /chats/{chat_id}/read` updates the member's read timestamp and marks all incoming messages in that chat as delivered and read.
- `GET /chats/{chat_id}/messages/{message_id}/receipts` returns each recipient account number with nullable `delivered_at` and `read_at` timestamps.
- WebSocket event `message.delivered` is emitted when a recipient acknowledges delivery; `chat.read` is emitted when a member marks the chat read.

Android methods: `markMessageDelivered(chatId, messageId, callback)` and `getMessageReceipts(chatId, messageId, callback)`. The app still needs to call these methods from its actual message receive/read lifecycle; merely receiving a WebSocket event does not automatically acknowledge delivery.
