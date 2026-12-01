# Krutogram Android API contract (draft)

Status: proposal only. These endpoints are not claimed to exist on the current FastAPI backend. Before implementing the Android client, compare this contract with the actual server routes and adapt either side deliberately.

## Design principles

- Krutogram identities are internal account IDs, not phone numbers and not SMS-capable numbers.
- Telegram bot delivery is an out-of-band login-code channel; it does not make a Telegram account the Krutogram identity.
- The Android client must never contain the Telegram bot token, database credentials, or server signing secrets.
- All API traffic must use HTTPS in production.
- Login codes are short-lived, single-use, rate-limited, and stored/verified server-side.
- Access tokens must be revocable; refresh tokens should be rotated and stored using Android Keystore-backed encryption.

## Proposed endpoints

### Request a login code

`POST /api/v1/auth/request-code`

Request:
```json
{ "account_number": "internal-number" }
```

Response:
```json
{ "challenge_id": "opaque-id", "expires_in": 300, "delivery": "telegram_bot" }
```

The response must not reveal whether an arbitrary account number belongs to another person. Apply per-account, per-IP, and per-device throttles.

### Verify a login code

`POST /api/v1/auth/verify-code`

Request:
```json
{ "challenge_id": "opaque-id", "code": "one-time-code" }
```

Response:
```json
{
  "access_token": "short-lived-token",
  "refresh_token": "rotating-refresh-token",
  "token_type": "Bearer",
  "expires_in": 900,
  "user": {
    "id": 1,
    "account_number": "internal-number",
    "username": "sample"
  }
}
```

The example values are illustrative only. Never log submitted codes or tokens.

### Current user

`GET /api/v1/me`

Authorization: `Bearer <access_token>`

Returns the authenticated user's public profile and internal account number.

### Refresh and revoke

- `POST /api/v1/auth/refresh` — rotate refresh token and issue a new access token.
- `POST /api/v1/auth/logout` — revoke the current session.
- `POST /api/v1/auth/logout-all` — revoke all sessions after explicit user confirmation.

## Messaging API still to define

Authentication alone does not provide messaging. The backend and Android client still need agreed contracts for:

- chat list and chat membership;
- message history pagination and message acknowledgements;
- sending/editing/deleting messages;
- delivery/read state and ordering;
- media upload/download with authorization and size limits;
- WebSocket or another persistent event channel;
- offline synchronization and reconnect cursors;
- push notifications that do not expose message contents by default.

## Compatibility gate

Do not connect the inherited MTProto `ConnectionsManager` to these REST endpoints. It expects MTProto framing, authorization keys, data-centre configuration, and Telegram TL objects. Use a dedicated HTTP/WebSocket API layer or implement/operate a genuinely MTProto-compatible server. Choose one transport architecture before replacing the login flow.
