# Krutogram Android Port Plan

## Scope

Create a separately branded Android client named Krutogram from this GPL-2.0 Telegram-derived codebase. Keep all work on the `krutogram/core-bootstrap` branch; do not modify `main`.

## Repository audit (2026-12-02)

- Android client is Java-based and has Gradle modules `:TMessagesProj`, `:TMessagesProj_App`, `:TMessagesProj_AppStandalone`, Huawei/HockeyApp variants, and tests.
- The current app branding is OwpenGram. The shared Gradle property `APP_PACKAGE` currently controls the application ID; the standalone and regular app modules use it.
- The client includes `org.telegram.owpengram` server-selection code and an MTProto transport stack in `ConnectionsManager`.
- The existing multi-server feature selects Telegram-compatible MTProto servers. It does not make a REST/FastAPI backend compatible with Telegram's MTProto protocol.
- The current login flow in `LoginActivity` is phone-number / Telegram MTProto authorization. Krutogram's internal account number and bot-issued one-time code require a new authentication flow and server API integration.
- The app currently contains OwpenGram-specific branding and server defaults. Those must be replaced with Krutogram-owned values before a public build.
- No GitHub Actions workflow directory was found in the repository tree during this audit.

## Architecture decision required

The existing FastAPI + SQLite Krutogram backend is a REST service, while the inherited messaging engine expects Telegram-compatible MTProto. These are different protocols. Do not point the inherited MTProto client at the REST API.

Preferred staged route:
1. Preserve the inherited messaging engine while auditing the upstream server protocol and licensing obligations.
2. Define a documented Krutogram REST API for bot-issued login codes, sessions, profiles, contacts, chats, messages, media and push delivery.
3. Build a native Android authentication/session adapter for that API.
4. Decide whether messaging will use a new REST/WebSocket implementation or a separately operated MTProto-compatible server. This is a major architectural choice; a login-screen change alone cannot deliver independent chats.
5. Remove Telegram account login and Telegram-only dependencies only after the Krutogram path works end-to-end.

## Planned implementation phases

### Phase 1 — safe app identity
- Give the app a unique Krutogram application ID and display name.
- Keep debug/release signing configuration out of source control; rotate any signing credentials that were committed.
- Retain a separate branch and avoid overwriting upstream history.

### Phase 2 — authentication contract
- Document request/response formats and error states for requesting a bot login code, verifying it, refreshing/revoking sessions, and fetching the user's internal Krutogram number.
- Never store bot tokens or signing secrets in the Android client.
- Use TLS, short-lived one-time codes, rate limits, and server-side session revocation.

### Phase 3 — native client integration
- Replace the phone-number login screens with internal-number / username and bot-code screens.
- Add secure session storage and API client code.
- Add backend connectivity and error handling tests.

### Phase 4 — messaging
- Implement or integrate the actual Krutogram messaging transport and persistence.
- Validate message delivery, ordering, offline sync, media transfer, multi-device sessions, and notifications.
- Do not label the app a working messenger until these end-to-end tests pass.

## Immediate safety and release notes

- The repository's Gradle configuration contains signing credential values. Treat them as exposed: rotate the keystore credentials, move secrets to CI/local untracked configuration, and review Git history before distributing builds.
- Public API identifiers are not equivalent to private credentials; nevertheless, all app credentials must be checked against their provider restrictions and replaced with Krutogram-owned credentials where required.
- The project is GPL-2.0. Preserve license notices and provide corresponding source for distributed modified binaries as required by the license.
- This audit is static source inspection only. No APK has been built or runtime-tested yet.
