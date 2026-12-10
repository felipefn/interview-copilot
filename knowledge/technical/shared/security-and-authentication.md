+++
title = "Security and Authentication"
source = "https://www.rfc-editor.org/rfc/rfc9700"
version = "OAuth 2.0 Security BCP (RFC 9700); NIST SP 800-63B-4"
verified = "2026-12-09"
+++

# Security and Authentication

## Authentication, authorization, and session boundaries

Authentication establishes an identity or verifier-backed session. Authorization decides whether the current subject can perform an operation on a resource. Enforce object-level permissions at the service boundary and use least privilege for service credentials. OAuth grants access to resources, while OpenID Connect adds an identity layer. For OAuth clients, follow current security guidance and use authorization code with PKCE where specified. Keep access tokens narrow in audience, scope, and lifetime.

## Secret handling and token validation

For a signed token, verify its signature against trusted issuer keys, expected algorithm, issuer, audience, and expiration before trusting claims. Design key rotation and session invalidation paths. Use a vetted identity library and established password storage guidance for applications responsible for credentials. Keep secrets out of telemetry and client bundles, and use secure platform storage for credentials persisted on devices. HTTPS protects data in transit and complements access control and secure storage.

## Defensive validation

Test cross-tenant access denial, expired and wrong-audience tokens, key rotation, revoked access, and privilege changes during active sessions. Verify that API errors and traces avoid exposing credential material. Exercise account recovery and authentication factor enrollment with the same scrutiny as sign-in. Track denied authentication and authorization events in aggregate and preserve audit records appropriate to the sensitivity of the operation.

See [NIST authenticator and lifecycle guidance](https://pages.nist.gov/800-63-4/sp800-63b.html).
