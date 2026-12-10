+++
title = "BLoC, Cubit, and Event Concurrency"
source = "https://bloclibrary.dev/bloc-concepts/"
version = "bloc event-handler API (bloc 8/9); bloc_concurrency 0.3.1"
verified = "2026-12-09"
+++

# BLoC, Cubit, and Event Concurrency

## State, intent, and ownership

A Cubit exposes methods that call `emit`. It fits flows where callers and transitions are simple, such as selecting a tab. A Bloc receives typed events through `add` and dispatches them through registered `on<E>` handlers. The event boundary makes sources of intent easier to trace and gives each handler a configurable event transformer. Model loading, value, and failure as explicit states. Keep immutable collections so equality-based state updates are reliable. Trigger navigation or a toast from a listener and keep builders focused on rendering.

## Choosing an EventTransformer

`concurrent` permits work to overlap and may finish out of order. `sequential` queues events for that handler, useful for an ordered mutation. `droppable` ignores arrivals while one event is in progress, useful for repeated submission taps with the same intent. `restartable` supersedes the earlier handler for a latest-wins flow, such as typeahead. These policies apply to the individual event registration. If two event classes mutate one shared resource, use a common serialization boundary or enforce the rule in the repository.

```dart
on<SearchChanged>(
  (event, emit) async {
    final matches = await repository.search(event.query);
    if (!emit.isDone) emit(SearchResults(matches));
  },
  transformer: restartable(),
);
```

In this handler excerpt, `SearchChanged` and `SearchResults` are feature types and `restartable` comes from `bloc_concurrency`.

## Stale requests and cancellation tests

A superseded handler does not guarantee that its underlying HTTP request has stopped. If useful, propagate a cancellation token supported by the HTTP client, and guard against late results. A Cubit can implement latest-wins with a monotonically increasing request ID checked before emitting. In deterministic tests, use controllable completers to finish requests out of order. Assert the exact emitted sequence, that duplicate submits cause one write, and that closing the Bloc or Cubit prevents late updates. Use the transformer and testing package APIs for the versions pinned by the app.

See the [bloc_concurrency API reference](https://pub.dev/documentation/bloc_concurrency/latest/).
