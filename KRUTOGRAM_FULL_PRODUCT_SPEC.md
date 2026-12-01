# Krutogram — full product specification (casino excluded)

## Product identity

Krutogram is an independent messenger based on the existing Telegram Android client. Preserve the familiar Telegram interface, interaction patterns, navigation and visual density. Do not replace it with an HTML prototype or a redesigned messenger.
The Android app must use Krutogram-owned accounts and services. It must not require a Telegram account or connect user traffic to Telegram servers once the independent backend is ready.

## Account identity and registration

- On registration, the user selects any country/territory from a complete, centrally maintained international calling-code catalogue.
- The server issues a virtual account number: selected country calling code + cryptographically random numeric suffix.
- Example format only: +44 followed by random digits. The number is an account identifier, not a real telephone number.
- The server guarantees global uniqueness with a database unique constraint and collision retry. Clients never generate the suffix.
- The number cannot receive SMS, has no SIM/carrier association and does not prove ownership of a real phone number.
- Registration uses the existing one-time bot-issued code plus a password. Login uses the complete generated account number and password.
- Passwords are salted and hashed server-side with a versioned password-hashing scheme. Sessions are opaque, expiring, revocable and stored hashed on the server.
- Support multi-device sessions, per-device labels, logout, remote revocation and account deletion.

## Core messenger

### Chats and messaging
- Private one-to-one chats, groups and broadcast channels.
- Message history, pagination, search, send, edit, delete, reply, forward, pin, reactions and media captions.
- Delivery and read receipts, unread counters, typing state, online/last-seen presence with privacy controls.
- Drafts, saved messages, archived chats, folders, mute, pin and notification settings.
- Reliable ordering, idempotency keys, retry handling and offline outbox.
- Live updates over a persistent authenticated transport and background synchronization after reconnect.
- Message deletion/edit permissions and group/channel roles enforced by the server.

### Contacts and discovery
- Username/profile search and contact discovery by Krutogram account number.
- Add/remove contacts, block/unblock, report, invite links and QR/deep links.
- Never upload the phone address book without explicit permission and a clear explanation.

### Media and files
- Images, video, documents, audio, voice messages and stickers.
- Upload/download with size limits, resumable transfers, thumbnails, MIME validation and access checks.
- Server-side authorization for every media reference; private media URLs must not be guessable or public by default.

### Calls and notifications
- Voice and video calls with explicit call signaling, permissions and connection-state UI.
- Push notifications, notification privacy controls, background delivery and token rotation.
- Calls and push are separate integration milestones; do not show functional controls until server and infrastructure support them.

### Profiles, privacy and safety
- Avatar, display name, username, bio and account number.
- Privacy controls for presence, read receipts, calls, profile photo and invitations.
- Block/report flows, spam throttling, rate limits, abuse review and account appeal.
- Account export and in-app account deletion with confirmation and server-side data lifecycle rules.

## Product systems

### Premium
Every account has the complete Premium entitlement for free by default. No paid subscription, paywall, expiry or paid-only tier. The server is authoritative for the entitlement.

### Stars
A Telegram-style Stars balance and ledger for supported digital gifts/features. Define server-authoritative issuance, spending, refunds, transfers (if allowed), idempotency and audit history before enabling transactions. Do not assume real-money value or payment integration.

### Gram
Gram is a separate Krutogram system and must never be merged with Stars. Its purpose, units, issuance, transferability, custody and value remain unspecified. Keep UI and API disabled/hidden until the owner defines these rules. Do not invent a cryptocurrency, exchange rate or cash-out feature.

### Gifts and collectible/NFT-style items
Catalog, send, receive, display, collect and inspect gift history. Collectible metadata, rarity, ownership and transfer history are server-authoritative. Any transfer or mint/revoke operation is permission-checked and audited. Do not claim blockchain functionality unless a real chain integration is designed and implemented.

## Administration and operations

- Separate owner/admin/moderator/support/read-only roles.
- Overview: users, active sessions, service health, registrations and recent incidents.
- User lookup by account number, username and internal ID; inspect sessions, restrictions and reports.
- Moderation: suspend/restore, rate limits, report queues, appeals and reasoned actions.
- Product operations: gift catalog, collectible inventory/ownership, Stars ledger, Gram only after specification, Premium entitlement flags.
- Country/calling-code catalogue management and account-number audit.
- Bot/API health, maintenance mode, backups, migration status and operational diagnostics.
- Append-only audit log with actor, target, action, reason, timestamp, request ID and outcome.
- Every privileged action is authorized server-side. Hiding a button is not security.

## Explicit exclusions

No casino, gambling, betting, roulette, slots, wagering, odds, house edge, payout games or gambling economy. Do not create screens, endpoints, database tables, admin controls or marketing copy for gambling.
No KR-prefixed account-number scheme. No KR coin wallet. No assumption that Gram is cryptocurrency or has monetary value.

## Technical architecture

The inherited Android app uses Telegram MTProto/TL types and ConnectionsManager. The current FastAPI API is not MTProto-compatible. Do not point ConnectionsManager at FastAPI.
Two valid paths:
1. Implement a fully compatible Krutogram MTProto server for the TL methods used by this fork; or
2. Keep the Telegram UI but replace the data/controller/network layer with Krutogram REST + WebSocket repositories and models.
The current codebase has only an early REST authentication client. It is not yet connected to the app's login flow or chat UI. The second path requires substantial replacement/adaptation of Telegram controllers and TL-bound screens. No production cutover until two independent Krutogram accounts can exchange messages, media and updates with Telegram services unavailable.

## Delivery order and release gates

1. Account catalogue, virtual number issuance, registration/login, secure sessions and account deletion.
2. Private chats, groups, message history, send/edit/delete, delivery/read state and live sync.
3. Contacts, profiles, search, privacy, blocking/reporting and offline recovery.
4. Media/file transfer, stickers, notifications and background sync.
5. Voice/video calling.
6. Stars and gifts/collectibles with server ledgers and audit.
7. Gram only after its rules are explicitly defined.
8. Admin panel, moderation, system operations, backup/restore and audit.
9. UI polish, accessibility, migration and release hardening.

Release gates:
- Compile on a configured Android SDK/NDK toolchain.
- Run instrumentation/unit tests and backend integration tests.
- Verify auth/session security, authorization, rate limits and privacy.
- Test two independent accounts end-to-end with Telegram services unreachable.
- Verify server restart, app restart, offline delivery and media persistence.
- Rotate exposed signing credentials and keep production secrets out of Git.
- Preserve GPL notices and source-distribution obligations.
- Do not claim APK readiness or feature completion until a signed build and real tests succeed.

## Current implementation status

This file is a target specification, not a statement that all listed features exist. The current branch contains a native API-client foundation and product/architecture documentation. The full backend, login UI integration, chat transport, media, calls, Stars, gifts, Gram and admin panel are not yet implemented or verified.