## Account number format (current product rule)

Krutogram does **not** use a `KR-` prefix or a special KR-number namespace. Each account receives a synthetic, globally unique account number made from a selected country's international calling code (for example `+44`) followed by randomly generated digits. The number is generated and reserved by the Krutogram server during registration; the client must never invent it locally. Use a complete country/calling-code selector, validate that the prefix is an officially assigned international calling code, and enforce uniqueness with a database constraint plus collision retry. Keep the complete number in international form (leading `+`, then digits; at most 15 digits after `+`). These are **Krutogram account IDs only**: they are not real telephone subscriptions, cannot receive SMS or calls, and must never trigger telecom verification or contact-number ownership assumptions. The Telegram bot may issue the one-time account-link code, but the server generates the final account number.

# Krutogram server compatibility plan

## Non-negotiable product requirement

Krutogram is a Telegram Android fork with its own server infrastructure. Preserve the existing Telegram Android interface and interaction patterns. Do not redesign the UI to hide missing backend functionality.

## What the repository currently does

- The Android client is built around Telegram's generated TL/RPC model (TLRPC) and ConnectionsManager.
- The inherited login flow in LoginActivity performs Telegram-style phone authorization and sends requests through the MTProto networking stack.
- KrutogramApiClient is a separate HTTP client for the current FastAPI /health, /auth/register and /auth/login routes.
- The legacy root-level FastAPI server returns profile data without sessions. A replacement backend/server.py now implements opaque access tokens and revocable device sessions, but is not yet deployed or runtime-tested. Refresh-token rotation is still absent.
- FastAPI does not implement chats, message history, contacts, media, calls, updates, push registration, Stars, gifts or Premium entitlements.

Therefore the existing FastAPI API cannot currently replace Telegram's server. Pointing ConnectionsManager at the FastAPI host would be a protocol error, not a server migration.

## Two viable engineering paths

### Path A — Krutogram MTProto-compatible server

Keep most Android networking and data/controller code. Build a Krutogram server implementing MTProto transport and the TL methods/types used by this fork.

Advantages: lowest disruption to Telegram UI and existing controllers; existing message, chat, media and update flows can be reused when their server methods are implemented.

Costs: this is a major server project, not a setting change. The server must support the exact TL schema/API layer and authorization flow expected by this client. It must implement updates, file transfer, media, calls/push integration and product-specific methods. A compatible handshake alone is not sufficient; methods invoked throughout the app must work.

### Path B — Replace the network/data layer with Krutogram HTTP + WebSocket APIs

Keep the visual UI, but replace Telegram controllers/repositories and their TL request dependencies with Krutogram data sources.

Advantages: can use the existing FastAPI backend as a starting point and allows a simpler custom server contract.

Costs: much larger Android refactor because Telegram UI screens are coupled to Telegram controllers and TL objects. Each feature needs an adapter or replacement repository and data model. Authentication must gain secure sessions first, followed by chats, membership, messages, sync, media, notifications, moderation, Stars, gifts and Premium APIs.

## Recommended staged implementation

1. Server decision and protocol spike: choose Path A or B explicitly; build a small end-to-end proof for health, login and one authenticated request; do not alter production login until this works.
2. Secure identity and sessions: virtual international account numbers are issued by the Krutogram bot, not Telegram SMS. Registration lets the user select any supported country; the server creates a unique virtual account number from its calling code plus random digits, and the existing bot-issued one-time code remains the registration proof. Login uses the full generated account number and password. These IDs are not real phone numbers and do not receive SMS. Login must return a random opaque session token (or equivalent protocol authorization key), with server-side expiry, rotation, logout and per-device revocation. Store only token hashes server-side; never log credentials or tokens; require HTTPS remotely.
3. Core messaging: private chats, groups, membership, send/history, edits/deletes, delivery/read state, update stream, offline sync and media upload/download. Verify two independent accounts can exchange messages without Telegram accounts or servers.
4. Telegram-style product features: preserve existing screens and add server-backed contacts, channels, stickers, gifts, Stars and Gram. Premium is enabled for every account for free; no purchase flow or expiry. Keep Stars and Gram separate. Do not guess Gram issuance, custody, transfers or value until its intended meaning is confirmed.
5. Cutover: only after feature-parity tests pass, make Krutogram auth the default launch flow and remove Telegram network dependencies from the user path. Keep a development-only health diagnostic; never silently fall back to Telegram servers.

## Acceptance tests

- Clean install can register using a bot-issued one-time code and a generated virtual international account number and sign in using virtual international account number + password.
- No phone/SMS/Telegram account is required.
- Two test accounts can exchange messages while Telegram services are unreachable.
- Chat history and media survive app restart and server restart.
- Revoking a device session prevents further authenticated API access.
- Android UI remains the inherited Telegram UI except for required Krutogram identity/auth text.
- Every account receives Premium without payment.
- Stars and Gram have separate server-side records and balances/ledgers if the product defines them as balances.
- The app does not claim a feature works until its server API is implemented and tested.

## Current status

This is an implementation plan, not a claim that a Krutogram server or independent messaging stack already exists. The current FastAPI API client is only an authentication/health foundation and is not yet wired into the inherited login flow.


## Product exclusions and identity

Retire every KR-prefixed identifier and field. Use the server-generated virtual international account number described in `KRUTOGRAM_API_CONTRACT.md`. Casino and all gambling-related features are explicitly excluded. The Telegram UI should remain visually familiar while the app's identity and account flows are Krutogram-owned.


## Account number standard (current product decision)

- Every account receives a server-generated, globally unique account number in international display format: `+<country calling code><random digits>`.
- The user chooses a country from the complete supported international calling-code list during registration. Do not limit the choice to a single country.
- The random subscriber digits are generated by the server using a cryptographically secure random generator; the client must never invent, reserve or alter them.
- The number is an internal Krutogram account identifier only. It is **not** a real carrier number, does not require a SIM/eSIM, SMS delivery, phone ownership or Telegram account, and must never be used to call or message a real phone.
- Enforce uniqueness in the database with a unique constraint and retry generation on collision. Return the assigned `account_number` after successful registration; login uses that exact number plus the account password.
- Store the selected `country_calling_code` and generated `account_number` as separate server fields. Keep the calling-code catalogue versioned and sourced from an authoritative international numbering list; country labels/flags are display metadata, not identity.
- Do not call these identifiers “KR numbers” or “KR identifiers”. The account number is simply the Krutogram number.
