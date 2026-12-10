+++
title = "Dart Asynchronous Programming and Isolates"
source = "https://dart.dev/language/concurrency"
version = "Dart 3.x; Isolate.run since Dart 2.19"
verified = "2026-12-09"
+++

# Dart Asynchronous Programming and Isolates

## Futures, streams, and scheduling

A `Future<T>` completes once with a value or error. A `Stream<T>` emits a series over time and may require ownership of a `StreamSubscription`. An isolate runs synchronous Dart callbacks one at a time. Awaiting I/O yields to the event loop, while parsing a large JSON response synchronously can still delay rendering. Prefer `Future.wait` for a small set of independent operations and bound concurrency for large fan-outs. A timeout on a Future limits how long the caller waits, and stopping the underlying work requires cooperation from its API.

## Isolates for CPU-bound work

An isolate has its own mutable state and event loop. Messages crossing the boundary must be sendable, and startup and data transfer can outweigh the benefit for a small job. `Isolate.run` suits a one-off native operation. A long-lived worker can amortize setup for recurring jobs through ports. Keep worker entry points narrow so closures do not accidentally capture UI state or native handles. On Flutter web, `compute` schedules the computation on the current event loop. Browser workers require a separate design if true parallelism is needed.

```dart
import 'dart:convert';
import 'dart:isolate';

Future<Object?> decodePayload(String payload) {
  return Isolate.run(() => jsonDecode(payload));
}
```

## Reproducible concurrency tests

Cancel subscriptions when their owner ends. Handle Futures where they are started, including fire-and-forget tasks that can fail. A broadcast stream generally delivers new events to current listeners, so keep current state separately if late subscribers need it. Test reordered completions, worker exceptions, shutdown, and the frame cost of transferring realistic payloads. Control completion with a `Completer` or a fake clock in unit tests and reserve real workers for integration coverage.
