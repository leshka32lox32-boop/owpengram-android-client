# Krutogram Android API Client Test Plan

## Scope

This plan covers the native Android REST client at
`TMessagesProj/src/main/java/org/telegram/messenger/krutogram/KrutogramApiClient.java`.
It does not claim that the API client is wired into Telegram's MTProto login flow or
that the full messenger is operational.

## Existing test infrastructure

The repository has an Android instrumentation test module
(`TMessagesProj_AppTests`) with AndroidX test runner and JUnit dependencies.
Its current instrumentation tests cover Telegram networking/database/native
scheme behavior. A Krutogram-specific instrumentation test class contains seven
local tests covering: HTTPS base URLs, loopback HTTP, rejection of remote
cleartext HTTP, preservation of the last valid URL after a rejected URL,
rejection of unsupported URL components/schemes, legacy plaintext-token cleanup,
and local-session material cleanup. These tests have been added but have not
yet been executed on an Android device or CI runner.

## Build configuration notes

The instrumentation module targets Android API 26 or newer and uses the
AndroidX instrumentation runner. Its debug build type currently points at the
repository's custom release keystore configuration rather than the standard
Android debug signing configuration. Do not treat a successful source review
as a successful build; verify signing inputs and rotate exposed release
credentials before producing or distributing APKs. No CI workflow has been
verified for this branch.

## Required test cases

### URL and transport
- Accept HTTPS API base URLs.
- Accept HTTP only for loopback development hosts.
- Reject non-loopback cleartext HTTP URLs.
- Do not follow redirects for API requests.
- Attach Bearer authorization only to protected endpoints.
- Do not attach an existing token to health, login, or registration requests.

### Authentication and session lifecycle
- Successful login/registration requires a non-empty server-issued token.
- Failed credentials preserve an existing valid local session.
- A successful new authentication replaces the previous session only after
  the response has been validated.
- Public authentication errors do not clear an existing session.
- HTTP 401 from a protected endpoint clears the invalid local session.
- Logout clears local credentials only after server confirmation.
- Network failure during logout preserves the local token.
- Session revocation reports success only when the server confirms it.

### Token storage
- On API 23+, persist only AES-GCM ciphertext and IV in preferences.
- Keep the AES key non-exportable in Android Keystore.
- On API 21-22, keep the token in memory only.
- Remove legacy plaintext token entries.
- If decryption fails, clear the unusable local session safely.

### Account and callback handling
- Parse account data from the documented nested or root response shape.
- Reject missing or malformed virtual international account numbers.
- Handle null callbacks without crashing.
- Deliver callbacks on the main thread.
- Do not convert exceptions thrown by consumer callbacks into JSON parse errors
  or invoke a second callback as a result.

### Session management
- Reject malformed session identifiers before making a request.
- Require a successful server response before reporting session revocation.
- Reject missing or malformed session arrays.

## Integration prerequisites

The current Termux backend source previously reviewed does not implement the
server-issued access-token lifecycle or the protected session endpoints described
in `KRUTOGRAM_API_CONTRACT.md`. These tests must not be treated as passing until
the backend implements the matching contract.

The current Android client also remains separate from Telegram's MTProto
`ConnectionsManager` and login flow. Passing API-client tests alone will not
make Telegram chats work against the Krutogram REST API.

## Release gates

- Add executable unit/instrumentation tests for the cases above.
- Run the Android test task on a configured Android SDK/NDK environment.
- Verify the backend contract against a disposable test server.
- Rotate exposed release-signing credentials before producing a public APK.
- Keep the original Telegram interface unchanged while integrating the new
  account and messaging transport.


## Virtual international account-number tests

- Registration submits a selected supported `country_calling_code`; the client does not generate the random suffix.
- Login accepts the complete generated account number and rejects malformed input.
- The API returns `account_number`, never a KR-prefixed identifier.
- Server integration tests verify uniqueness under concurrent registration and collision retry.
- The country picker loads the full server-maintained country catalogue and handles loading, empty, and error states.
- UI copy makes clear that these identifiers are virtual account IDs, not real SIM/SMS phone numbers.
