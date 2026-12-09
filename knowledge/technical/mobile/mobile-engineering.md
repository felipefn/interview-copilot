+++
title = "Mobile engineering"
source = "Interview Copilot starter knowledge"
version = "1"
+++

# Mobile engineering

## Architecture and state

Keep UI rendering separate from domain rules and data access. Model loading,
error, and content states explicitly and expose them through observable state.
Flutter widgets should build from state, with Dart repositories handling cached
and remote data. On Android, a Kotlin ViewModel can expose state through
StateFlow. On iOS, a SwiftUI view can observe a model while async work respects
view lifetime and updates UI state on the main actor.

## Performance and offline behavior

Measure frame times and memory on representative devices before optimizing.
Keep main-thread work short, paginate large collections, and decode images at
the size required by the UI. For offline work, use a local store as the UI's
source of truth and retry pending writes when connectivity returns. Choose
conflict resolution according to the data, such as a server version check for
records that can be edited on multiple devices.

## Platform integration and testing

Use a narrowly scoped Flutter platform channel when an OS feature needs Kotlin
or Swift code. Verify contract errors and callback lifecycles at the boundary.
Test domain logic and state transitions with unit tests, critical screens with
UI tests, and permission or background behavior on representative devices.
