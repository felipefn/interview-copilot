+++
title = "REST APIs and WebSockets"
source = "https://www.rfc-editor.org/rfc/rfc9110"
version = "HTTP Semantics RFC 9110 and WebSocket Protocol RFC 6455"
verified = "2026-12-09"
+++

# REST APIs and WebSockets

## HTTP resource semantics

Model stable resource identifiers and use HTTP method semantics consistently. `GET` is safe, while `PUT` and `DELETE` are idempotent with respect to the intended effect. Repeating an idempotent request can still produce a different status code. Define a deduplication contract if a `POST` creating an order must tolerate retry. Use `ETag` with `If-Match` for conditional updates and return a clear conflict or failed-precondition response when the resource changed. Cache only responses with suitable freshness and privacy policies.

## WebSocket lifecycle and reconnect

WebSockets provide bidirectional messaging over a long-lived connection. Define message schema, ordering within the application, and any acknowledgement or resume mechanism. A connection can drop after the server commits an action but before the client sees the result. Resume with a verified cursor or request a fresh snapshot after reconnect. Bound outbound buffers, detect idle or dead peers, and handle slow clients explicitly. Use HTTP endpoints for snapshot and mutation flows when a separate streaming channel is enough.

## Contract and failure tests

Test consistent status codes, schema evolution, pagination, conditional requests, and duplicate mutation submission. For WebSockets, validate authorization at connection and appropriate message boundaries, connection loss, resubscription, stale cursors, and queue overflow. Exercise production-style proxies and idle timeouts. Avoid treating the network's live message order as a substitute for application-level replay and deduplication after disconnect.

See [RFC 6455](https://www.rfc-editor.org/rfc/rfc6455).
