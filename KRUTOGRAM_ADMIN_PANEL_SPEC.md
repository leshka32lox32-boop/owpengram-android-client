## Account number format (current product rule)

Krutogram does **not** use a `KR-` prefix or a special KR-number namespace. Each account receives a synthetic, globally unique account number made from a selected country's international calling code (for example `+44`) followed by randomly generated digits. The number is generated and reserved by the Krutogram server during registration; the client must never invent it locally. Use a complete country/calling-code selector, validate that the prefix is an officially assigned international calling code, and enforce uniqueness with a database constraint plus collision retry. Keep the complete number in international form (leading `+`, then digits; at most 15 digits after `+`). These are **Krutogram account IDs only**: they are not real telephone subscriptions, cannot receive SMS or calls, and must never trigger telecom verification or contact-number ownership assumptions. The Telegram bot may issue the one-time account-link code, but the server generates the final account number.

# Krutogram Admin Panel — implementation specification

## Status

This is the required product and engineering specification for the Krutogram administration panel. It is not presented as an implemented or working admin panel yet: the currently documented FastAPI backend exposes health and account registration/login only, and has no admin API, roles, or authenticated sessions.

## Product goals

Provide a separate, owner-controlled administration area for operating Krutogram without exposing privileged controls to ordinary accounts.

## Navigation

1. **Overview**
   - total accounts, active accounts, issued international account numbers, registration activity;
   - API and bot health;
   - recent security and system events.
2. **Users**
   - search by international account number, username, internal user ID;
   - inspect account status, creation date, gift/NFT collection and linked identifiers;
   - suspend/restore accounts with a mandatory reason;
   - inspect active sessions and revoke them.
3. **Gifts, NFTs and Stars**
   - issue and manage gifts, collectible items and NFT-style assets;
   - inspect ownership, collection history and transfers;
   - configure gift catalogues, rarity metadata and availability;
   - manage Stars as a Telegram-style digital balance, separate from Gram;
   - manage Gram as a separate product system; its exact earning, spending and transfer rules remain to be specified;
   - show Premium as enabled for every account by default, with no payment, subscription expiry or paid-only tier;
   - do not introduce a KR coin wallet.
4. **international account numbers**
   - inspect generated account numbers and ownership;
   - review number-generation history and bot-originated link-code requests;
   - revoke or reassign only through an audited workflow.
5. **Moderation**
   - review reports and account restrictions;
   - apply time-limited restrictions with reason and expiry;
   - preserve an appeal/review trail.
6. **Logs and investigation**
   - searchable audit log for admin actions, auth events and relevant system errors;
   - correlate events by account and request ID;
   - redact passwords, bot tokens, session tokens and other secrets.
7. **System / bot**
   - API and bot health, queue status, configuration status;
   - safe operational controls such as maintenance mode and bot pause/resume;
   - never display secret values in the UI.

## Authorization and security requirements

- Admin access is server-authorized; hiding a button in Android is not authorization.
- Use explicit roles: owner, administrator, moderator, support, read-only auditor.
- Require a separate admin grant; a normal Krutogram account must not become an admin by changing a client-side preference.
- Require a fresh authenticated admin session for sensitive operations; support session expiry, revocation and device/session inventory.
- Enforce least privilege per endpoint and per action.
- Require a reason for sensitive actions and write an immutable audit event.
- Use HTTPS for all remote API traffic, rate limits, CSRF protection for any browser-based panel, and safe input validation.
- Never put admin credentials, bot tokens, signing keys or server secrets in the Android APK or repository.
- Use confirmation steps for destructive actions and collectible transfers; record every issue, transfer, revoke or moderation action in an append-only audit history.
- Log actor ID, action, target ID, timestamp, request ID, outcome and reason; never log passwords or bearer tokens.

## Account-number administration

- Browse the complete supported country/territory catalogue and calling codes.
- Inspect generated virtual account numbers, selected country, creation time, and account owner.
- Search by full account number or internal account ID.
- Revoke/reissue only through a reasoned, audited workflow; never recycle an identifier while references exist.
- These identifiers are not phone subscriptions and do not imply SIM/SMS ownership.

## Casino exclusion

No casino, gambling, betting, wagering, odds, payout, roulette, slot, or gambling economy modules are permitted in the product or admin panel.

## Backend API milestones

The current API contract has no session token and no admin routes. Before the panel can be functional, implement:

- session creation, expiry, rotation and revocation;
- server-side role and permission records;
- `GET /admin/overview`;
- `GET /admin/users` and `GET /admin/users/{id}`;
- `POST /admin/users/{id}/suspend` and `POST /admin/users/{id}/restore`;
- `GET /admin/gifts` and `POST /admin/gifts/issue`;
- `GET /admin/nfts` and audited NFT/collectible transfer or revoke operations;
- Stars and Gram balance/ledger/catalogue endpoints, after their rules and abuse controls are defined;
- a server-authoritative Premium entitlement that is automatically enabled for every account and cannot be sold or expire;
- `GET /admin/account-numbers`;
- `GET /admin/audit-log`;
- `GET /admin/system/health`;
- `POST /admin/system/maintenance` and controlled bot operations.

Every endpoint must enforce permissions on the server, validate input, rate-limit requests and emit audit events. These are proposed routes, not existing endpoints.

## Android integration

- Add a dedicated native Admin section, separate from normal Settings.
- Show it only when the server confirms the current account has an admin role.
- Keep authorization checks on every API call; client-side visibility is only presentation.
- Use paginated lists, search, detail screens and explicit confirmation dialogs.
- Show read-only overview first; enable mutations only after the backend permission and audit infrastructure is live.

## Acceptance criteria

- A regular account cannot access any admin endpoint, even by manually crafting HTTP requests.
- Each privileged action is permission-checked and audited server-side.
- Admin sessions can be revoked independently.
- Gift/NFT issuance and transfers are traceable, permission-checked and idempotent.
- No KR coin balance or coin economy exists.
- Every account receives the complete Krutogram Premium feature set at no cost.
- Stars and Gram are separate systems and must never be silently merged.
- Secrets never appear in logs, client bundles or API responses.
- UI clearly distinguishes unavailable backend features from working controls.


## Account number standard (current product decision)

- Every account receives a server-generated, globally unique account number in international display format: `+<country calling code><random digits>`.
- The user chooses a country from the complete supported international calling-code list during registration. Do not limit the choice to a single country.
- The random subscriber digits are generated by the server using a cryptographically secure random generator; the client must never invent, reserve or alter them.
- The number is an internal Krutogram account identifier only. It is **not** a real carrier number, does not require a SIM/eSIM, SMS delivery, phone ownership or Telegram account, and must never be used to call or message a real phone.
- Enforce uniqueness in the database with a unique constraint and retry generation on collision. Return the assigned `account_number` after successful registration; login uses that exact number plus the account password.
- Store the selected `country_calling_code` and generated `account_number` as separate server fields. Keep the calling-code catalogue versioned and sourced from an authoritative international numbering list; country labels/flags are display metadata, not identity.
- Do not call these identifiers “generated account numbers” or “generated account numbers”. The account number is simply the Krutogram number.


## Explicitly excluded

No casino, gambling, betting, wagering, slots, roulette or chance-based games. Do not add casino controls, odds editors, betting logs or gambling analytics.
