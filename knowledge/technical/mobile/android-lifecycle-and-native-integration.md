+++
title = "Android Lifecycle and Native Integration"
source = "https://developer.android.com/guide/components/activities/activity-lifecycle"
version = "Android Activity lifecycle and AndroidX Lifecycle / WorkManager"
verified = "2026-12-09"
+++

# Android Lifecycle and Native Integration

## Activity, ViewModel, and process lifetime

Android can recreate an Activity for configuration changes or after process death. A ViewModel survives configuration changes within its owner, while reconstruction after process death needs saved state or durable storage. Use `SavedStateHandle` for lightweight inputs such as a selected ID and a repository for durable data. Release views and callbacks at their actual owner boundary. Collect `StateFlow` for a visible screen with lifecycle-aware collection such as `repeatOnLifecycle` at `STARTED`, which cancels and restarts the collection as the activity moves across the state boundary.

## Host API ownership in a Flutter plugin

Register engine-scoped channels with the engine and detach them when the engine detaches. If a capability needs an Activity, implement the Activity-aware embedding hooks and release the old binding during configuration changes. Do UI operations and permission requests with the current Activity. Handle requests received while none is attached. For deferred durable work with constraints, consider WorkManager, which persists scheduled work and can retry across process lifetimes. Exact timing depends on platform conditions and scheduling constraints.

## Kotlin lifecycle and integration tests

Route pending permission results back to the matching request and remove listeners during detach. A singleton holding an Activity can leak entire view hierarchies. Exercise rotation, backgrounding, process recreation, denial, and engine attachment without an Activity. In unit tests, use a fake repository and coroutine test scheduler. In instrumentation tests, exercise real lifecycle transitions, callback registration, and work constraints.

See [saved state](https://developer.android.com/topic/libraries/architecture/viewmodel/viewmodel-savedstate) and [WorkManager scheduling](https://developer.android.com/develop/background-work/background-tasks/persistent).
