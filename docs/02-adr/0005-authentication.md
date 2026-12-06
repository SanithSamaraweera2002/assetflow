# ADR-0005: EdDSA JWT access tokens + rotating refresh tokens with reuse detection

**Status:** Accepted

## Context
SPA client, first-party only. Requirements: Argon2id passwords, short-lived asymmetric JWTs with key rotation via `kid`, rotating refresh tokens with theft detection, HttpOnly/Secure/SameSite refresh cookie.

## Options
1. Server-side sessions (opaque cookie, Redis/DB). Simplest and revocable, but stateless JWT verification avoids a session lookup on every request.
2. **Short-lived JWT + opaque rotating refresh token.**
3. Delegate to an IdP (Keycloak/Auth0, OIDC). Best in production, hides the engineering we want to show. Documented as the production path.
4. Long-lived JWT only: no revocation. Rejected.

## Decision
**Passwords:** Argon2id (argon2-cffi), parameters benchmarked to ~100–250 ms on the dev machine and recorded; hash upgrade-on-login if parameters change; hashing runs in a bounded thread pool so the event loop stays free.
**Access token:** JWT signed **EdDSA (Ed25519)**, header `kid`, `alg` pinned server-side (never taken from the token), claims `iss, aud, sub, tid, roles, iat, nbf, exp (10 min), jti`. Keys loaded from env/secret files; JWKS-style key set with `active` and `retiring` keys so rotation = add new key → switch signer → remove old after max token lifetime. Held in SPA memory only (not localStorage).
**Refresh token:** 256-bit random opaque value, stored **hashed (SHA-256)** with `family_id`, `parent_id`, `expires_at`, `used_at`, `revoked_at`. Delivered in cookie `__Host-` prefixed where possible: `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth`. Each refresh **rotates**: old token marked used, new one issued in same family.
**Reuse detection:** presenting a token already `used_at`-marked means theft or replay → **revoke the whole family**, audit-log it, force re-login. A small race grace window (e.g. 10 s, same IP/UA fingerprint) tolerates double-submit from flaky networks; configurable and tested.
**CSRF:** refresh/logout endpoints require the cookie plus a custom header and a matching `Origin`; SameSite=Strict is a second layer. Access-token endpoints use the `Authorization` header, so are not CSRF-prone.
**Lockout/abuse:** login rate-limited per IP and per username (ADR-0007 limiter); constant-time responses and generic errors to prevent user enumeration; dummy hash verify on unknown users.

## Consequences
- Access tokens cannot be revoked before expiry (≤10 min). Mitigation: short TTL; on role change or deactivation we bump `users.token_version` and policy checks compare `tv` claim for privileged routes only (kept small to preserve statelessness).
- Test "simulate token theft": attacker and victim both refresh from one token; assert second use revokes family and both are logged out.

## Trade-offs
EdDSA support varies across third-party JWT consumers; irrelevant for a first-party API, and RS256 can be selected by config. Refresh table grows; a purge job deletes expired families.

## Residual risks
No MFA in v1; XSS could steal the in-memory access token (mitigated by CSP, no `dangerouslySetInnerHTML`, short TTL).
