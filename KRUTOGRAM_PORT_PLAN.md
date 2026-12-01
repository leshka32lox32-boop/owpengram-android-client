## Account number format (current product rule)

Krutogram does **not** use a `KR-` prefix or a special KR-number namespace. Each account receives a synthetic, globally unique account number made from a selected country's international calling code (for example `+44`) followed by randomly generated digits. The number is generated and reserved by the Krutogram server during registration; the client must never invent it locally. Use a complete country/calling-code selector, validate that the prefix is an officially assigned international calling code, and enforce uniqueness with a database constraint plus collision retry. Keep the complete number in international form (leading `+`, then digits; at most 15 digits after `+`). These are **Krutogram account IDs only**: they are not real telephone subscriptions, cannot receive SMS or calls, and must never trigger telecom verification or contact-number ownership assumptions. The Telegram bot may issue the one-time account-link code, but the server generates the final account number.

# Krutogram Android port plan

## Current branch

All changes are isolated on `krutogram/core-bootstrap`. The default `main` branch has not been changed.

## UI preservation requirement

Krutogram is a Telegram Android fork with its own server infrastructure, not a ground-up messenger redesign. Preserve the inherited Telegram interface and interaction patterns as closely as possible: navigation, chat list, conversations, contacts, profiles, settings, menus, animations, layout and controls should remain familiar and visually consistent with the upstream client.

Do not introduce a redesigned Krutogram-specific UI or replace Telegram screens with custom layouts unless a server/authentication integration makes a narrowly scoped change unavoidable. Branding changes (app name, launcher icon and product identity) are allowed, but the product UI should otherwise remain the Telegram UI. Add Gram, Stars, gifts and the free Premium entitlement by integrating into the existing Telegram-style screens and flows rather than redesigning them.

## Repository audit

- Java-based Android client derived from Telegram for Android under GPL-2.0-or-later.
- Main code module: `:TMessagesProj`; application variants include `:TMessagesProj_App` and `:TMessagesProj_AppStandalone`.
- The inherited app uses MTProto and its original phone-number authorization flow.
- The inherited OwpenGram server selector supports Telegram-compatible MTProto servers; it is not a generic REST backend adapter.
- The Krutogram FastAPI backend is a separate protocol and requires a native HTTP/WebSocket layer. A new backend/server.py identity/session implementation is now included in this repository.

## Changes committed

- Application ID changed to `com.krutogram.messenger`.
- Debug and release launcher labels now use Krutogram resources.
- README replaced with an accurate Krutogram bootstrap status.
- Added `KrutogramApiClient.java` for the existing FastAPI routes:
  - `GET /health`
  - `POST /auth/register` with `country_calling_code`, bot-issued `code`, and `password`; the server generates `account_number`
  - `POST /auth/login` with `account_number` and `password`
- The API client runs network calls off the UI thread, reports results on the main thread, supports a configurable base URL, permits plain HTTP only for loopback development, and does not store passwords.
- Added `KRUTOGRAM_API_CONTRACT.md` describing the actual backend contract and missing functionality.

## Important backend limitation

The legacy root-level server.py returns account profile data without a session token. A replacement implementation now exists at backend/server.py: it generates virtual international account numbers and implements opaque expiring sessions, /auth/me, logout and session revocation. It still needs deployment in Termux and runtime verification before chat integration.

First-time app registration uses an eight-digit Telegram bot `/link` code, expiring after five minutes. The user selects an international calling code; the server generates a globally unique synthetic account number by appending random digits. Later login uses that account number and app password. It is an account ID, not a real phone number, and does not use SMS or carrier services.

## Stage 2 — Krutogram identity and server sessions (in progress)

The identity/session layer is being hardened before the inherited Telegram login flow is replaced.

Implemented on this branch:
- Server-generated virtual international account numbers and the complete calling-code catalogue.
- Password hashing with PBKDF2-HMAC-SHA256 and one-time bot-link-code registration.
- Opaque random bearer tokens; only token hashes are stored server-side.
- 30-day server sessions, authenticated `/auth/me`, session listing, per-session revocation and server-confirmed logout.
- Android token persistence encrypted with Android Keystore on API 23+; API 21–22 keeps the token in memory only.
- Android registration/login requests now identify the device model so sessions can be distinguished in the session list.
- Persistent registration-code and login throttling: eight failed attempts per IP (registration) or account/IP pair (login) in a 15-minute window, followed by a 15-minute lockout.

Still required before stage 2 can be called complete:
- Verify the server-backed country picker and registration flow against the deployed Termux backend.
- Verify registration, login, restart/session restore, logout and revocation against the deployed Termux backend.
- Add server URL configuration for remote deployments; the default remains loopback for same-device Termux development.
- Backend automated tests pass in GitHub Actions.
- Finish Android Java compilation, then build and test the APK on a device.

The native login UI is now connected to the Krutogram API for normal login mode, including registration, session restore, logout, a server-backed country picker and a device-session list with revocation of other sessions. Successful API authentication does **not** yet enter the messenger: the inherited chat/data layer still uses Telegram MTProto. No APK build or end-to-end device test is claimed.

## Messaging architecture

Do not connect the inherited MTProto `ConnectionsManager` to the FastAPI REST API. They are incompatible protocols.

The next architectural milestone is a real authenticated messaging API, likely REST for history/actions plus WebSocket for live events. Required features include chats, membership, message history, send/edit/delete, delivery/read state, media transfer, offline sync, and notifications. The Android client then needs a dedicated native repository/data layer for those endpoints.

## Security and release blockers

- Signing credential values are present in the repository's Gradle configuration. Treat them as exposed and rotate them before distributing any APK. Removing them safely also requires updating the signing configuration and replacing the keystore; do not silently break builds by deleting them without a replacement.
- Keep bot tokens, database secrets, session signing keys, and production credentials out of the Android APK and Git history.
- Production API endpoints must use HTTPS. The Android API client defaults to `http://127.0.0.1:8000` for same-device Termux development only.
- Preserve GPL notices and meet source-distribution obligations for modified binaries.

## Verification status

- GitHub file writes on this branch succeeded.
- Key branding and package settings were fetched again from GitHub after committing.
- The Android API client has not been compiled, run, or tested on a device.
- No APK has been produced.
- The inherited phone-number/MTProto login is still present and has not yet been replaced.


## Required admin panel

The admin panel is a first-class Krutogram requirement. Its implementation contract is documented in [KRUTOGRAM_ADMIN_PANEL_SPEC.md](KRUTOGRAM_ADMIN_PANEL_SPEC.md). The specification covers overview, user investigation, moderation, gifts/NFT collectibles and Stars, identifier issuance, audit logs, bot/system operations, roles and server-side authorization.

The panel is **not yet functional**: the current backend contract has no admin roles, admin endpoints or session tokens. Do not expose fake admin controls or rely on hiding UI elements as security. Implement server-side sessions and permission checks before enabling privileged operations.


## Product decision: no coins

Krutogram has no KR coin wallet or coin economy. The product direction is gifts, NFT-style collectibles, Telegram-style Stars and a separate Gram system. Stars and Gram must remain distinct; Gram's exact mechanics still need product definition. All users receive the full Premium feature set for free, with no paid subscriptions or expiry. Admin tooling must manage gifts, collectibles, ownership/transfers, Stars and Gram, not coin balances. The current legacy backend `coins` response field is not a product feature and should be removed/deprecated server-side when backend source is available.


## Server migration architecture

The detailed server compatibility analysis is documented in [KRUTOGRAM_SERVER_COMPATIBILITY.md](KRUTOGRAM_SERVER_COMPATIBILITY.md). The current FastAPI auth API is not MTProto-compatible and cannot replace Telegram's server by changing a URL. Preserve the Telegram UI and choose either a Krutogram MTProto-compatible server or a staged replacement of the Android network/data layer with Krutogram HTTP/WebSocket APIs. Do not switch the default login flow until secure sessions and an end-to-end two-account messaging test pass.


## Account identity update

The old KR-prefixed identifier concept is retired. New accounts receive a virtual international identifier: a selected country's calling code followed by random digits generated server-side. The supported country list must be complete and maintained centrally. The server guarantees uniqueness; clients never generate suffixes. These are account IDs, not real telephone numbers, and must not be represented as SMS-capable phone numbers.

## Complete feature scope (casino excluded)

The intended product scope is: independent account registration/login and sessions; private chats; groups and channels; contacts and search; message send/edit/delete/reply/forward/pin/reactions; delivery/read state and online/presence; file, image, video, audio, voice-message and document sharing; stickers, emoji and themes; push notifications and offline synchronization; voice/video calls; profiles, privacy, blocking and reporting; multi-device session management; Stars; Gram as a separate not-yet-defined system; gifts and collectible/NFT-style ownership; free Premium for every account; moderation and owner admin panel; audit logs, backups, health and bot operations. Casino, betting, gambling, odds and wagering features are explicitly out of scope and must not be implemented or included in navigation.

This list is the target scope, not a claim that these features are already implemented. Deliver in dependency order: identity/sessions, core messaging, sync/media, social features, calls/notifications, Stars/gifts/collectibles, Gram after rules are confirmed, then admin/moderation. Preserve the inherited Telegram visual language and screens.


## Account number standard (current product decision)

- Every account receives a server-generated, globally unique account number in international display format: `+<country calling code><random digits>`.
- The user chooses a country from the complete supported international calling-code list during registration. Do not limit the choice to a single country.
- The random subscriber digits are generated by the server using a cryptographically secure random generator; the client must never invent, reserve or alter them.
- The number is an internal Krutogram account identifier only. It is **not** a real carrier number, does not require a SIM/eSIM, SMS delivery, phone ownership or Telegram account, and must never be used to call or message a real phone.
- Enforce uniqueness in the database with a unique constraint and retry generation on collision. Return the assigned `account_number` after successful registration; login uses that exact number plus the account password.
- Store the selected `country_calling_code` and generated `account_number` as separate server fields. Keep the calling-code catalogue versioned and sourced from an authoritative international numbering list; country labels/flags are display metadata, not identity.
- Do not call these identifiers “KR numbers” or “KR identifiers”. The account number is simply the Krutogram number.


## Explicitly excluded

- Casino, betting, gambling, roulette, slots and wagering features are not part of Krutogram and must not be implemented or exposed in the admin panel.
