# Krutogram Android API integration

This document records the actual authentication contract found in the user's existing Krutogram backend source, plus the remaining gaps for a native messenger client.

## Existing endpoints

### Health

`GET /health`

Expected response: `{"status":"ok","service":"krutogram"}`.

### First-time app registration

`POST /auth/register`

JSON request:
```json
{
  "kruto_number": "KR-ACCOUNT-NUMBER",
  "code": "8-digit-code-from-bot",
  "password": "at-least-8-characters"
}
```

The code is issued by the Telegram bot's `/link` flow, is tied to the user who requested it, expires after five minutes, and is marked used after successful registration.

Success response:
```json
{
  "success": true,
  "message": "Аккаунт зарегистрирован",
  "account": {
    "kruto_number": "KR-ACCOUNT-NUMBER",
    "display_name": "..."
  }
}
```

### Subsequent login

`POST /auth/login`

JSON request:
```json
{
  "kruto_number": "KR-ACCOUNT-NUMBER",
  "password": "..."
}
```

Success response has the same `success/message/account` envelope as registration.

## Android implementation added

`TMessagesProj/src/main/java/org/telegram/messenger/krutogram/KrutogramApiClient.java` is a native Java HTTP client for these three routes. It:
- performs requests off the UI thread and delivers callbacks on the main thread;
- validates and normalizes KR numbers;
- supports a configurable API base URL;
- permits plain HTTP only for loopback development (`127.0.0.1` / `localhost`); remote servers must use HTTPS;
- does not persist passwords or log credentials.

Default base URL is `http://127.0.0.1:8000`, suitable only when the API server is running on the same Android device. Configure a remote HTTPS URL through `setBaseUrl()` before using a hosted backend.

## Blocking backend gaps

The current auth endpoints return profile data but do not issue an access token, refresh token, or revocable session. That is not sufficient for a secure messenger. Before connecting chat APIs, the backend must add:
- random opaque session tokens, storing only token hashes;
- expiry, rotation, logout/revocation, and per-device session records;
- authenticated `/me`, chat, message, upload and download routes;
- request throttling and generic auth failure messages;
- HTTPS at the public deployment edge.

The current app's inherited Telegram MTProto messaging engine cannot consume this REST API. The Android client needs a separate REST/WebSocket messaging layer or a genuinely MTProto-compatible Krutogram server.

## Important

The Java API client is a foundation, not a finished login screen. It has not yet been wired into `LoginActivity` or runtime-tested on a device. The inherited phone-number/MTProto login remains present until the replacement flow is implemented and tested.


## Product decision: no coin economy

Krutogram will not have KR coins or a coin wallet. The existing backend source currently includes a legacy `coins` field in its account response; that is inherited backend behavior, not a product requirement. The Android client no longer models or displays a coin balance. The backend should remove or deprecate the field when its source is next updated.

The product supports gifts, collectible/NFT-style items, Stars and Gram as distinct systems. Stars should follow the familiar Telegram-style digital balance concept for supported digital purchases and gifts, subject to Krutogram's own server-side rules. Gram is a separate product system; its precise purpose, issuance, spending and transfer rules are not yet specified and must not be guessed during implementation. Neither Stars nor Gram is a KR coin wallet. Gift/NFT issuance, ownership and transfers must be server-authoritative and auditable.

## Product decision: Premium for everyone

Every Krutogram account receives the full Premium feature set for free by default. There are no paid Premium subscriptions, payment gates, subscription expirations or paid-only Premium tiers. The server should expose Premium as an always-enabled entitlement for all accounts, while still allowing the owner to manage feature flags for maintenance or safety without charging users.

## Hosting note

A self-hosted API running on the owner's phone can serve as the initial host, but it is available only while the phone, network and server process remain reachable. Use persistent backups and avoid storing irreplaceable collectible ownership solely in volatile app state. A stable always-on host can be considered later without changing the client-facing API.


## Session response contract (required backend change)

The current backend does **not** issue sessions yet. The Android API client now supports an optional opaque token in successful `/auth/register` and `/auth/login` responses. The backend should add a top-level `access_token` field (preferred; `session_token` is accepted for transition compatibility) and return it only after successful credential verification. The token must be cryptographically random, scoped to one device/session, expire, and be revocable. Store only a secure hash of the token server-side. Never put the token in the `account` profile object or logs.

Authenticated non-public API requests from the Android client automatically send `Authorization: Bearer <token>` when one has been issued. `/health`, `/auth/login` and `/auth/register` are deliberately excluded. `clearLocalSession()` clears the token on this device only; it does not revoke the server-side session. A server logout/revoke endpoint is still required.

The client-side token handling is preparatory. Until the backend implements and tests token issuance and authenticated endpoints, `Account.hasSession` will be false and authenticated messaging is not available.


## Android session token storage hardening

On Android API 23 and newer, the client encrypts opaque session tokens with AES-GCM using a non-exportable key held by Android Keystore. SharedPreferences stores only the ciphertext and IV. If encryption or decryption fails, the client will not send the unreadable persisted token. On API 21-22, a token is held in process memory only and is not persisted. The client also removes the legacy plaintext token preference during startup. This protects local-at-rest storage; it does not replace HTTPS, server-side token hashing, expiry, rotation or revocation.
