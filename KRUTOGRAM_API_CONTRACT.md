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

The product may support gifts, collectible/NFT-style items and Stars. These must be modelled as separate features with explicit ownership and transfer rules; do not silently treat Stars as KR coins. Gift/NFT issuance and ownership should be server-authoritative and auditable.

## Hosting note

A self-hosted API running on the owner's phone can serve as the initial host, but it is available only while the phone, network and server process remain reachable. Use persistent backups and avoid storing irreplaceable collectible ownership solely in volatile app state. A stable always-on host can be considered later without changing the client-facing API.
