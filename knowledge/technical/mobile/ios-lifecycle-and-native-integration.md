+++
title = "iOS Lifecycle and Native Integration"
source = "https://developer.apple.com/documentation/UIKit/managing-your-app-s-life-cycle"
version = "UIKit scenes on iOS 13+; SwiftUI scenePhase on iOS 14+; Swift 5.5+ concurrency"
verified = "2026-12-09"
+++

# iOS Lifecycle and Native Integration

## Process and scene ownership

For a UIKit app using scenes, the app delegate owns process-level launch concerns and each scene delegate owns a scene's transition and UI resources. A process can host several scenes, so one scene going to the background may coexist with another active scene. In SwiftUI, observe `scenePhase` at the appropriate scope and connect scene transitions to refresh and resource ownership. Persist important user changes as they happen because background execution time and termination callbacks are limited.

## Swift tasks and Flutter integration

Isolate UI state on `@MainActor`. An async function can suspend, while CPU-heavy code executed on the main actor still occupies it. Keep processing behind an appropriately isolated service and return to the main actor to update UI or platform objects requiring it. In a Flutter plugin, keep engine registration separate from presentation of native UI. Resolve a view controller from the relevant scene or use an explicit host, and release engine-scoped handlers when their owner ends.

## Cancellation and lifecycle tests

Cancel view- or scene-scoped tasks when their result is no longer needed. Cancellation is cooperative, so verify it before applying a result that may refer to a dismissed view. Capture callbacks with deliberate ownership and remove NotificationCenter observers or native listeners when appropriate. Unit-test actor-isolated state with injected services and exercise scene transitions, denied permissions, reattachment to the engine, and late callback delivery using device or simulator integration tests.

See [Apple's SwiftUI scene phase reference](https://developer.apple.com/documentation/swiftui/scenephase) and [Swift Evolution SE-0316](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0316-global-actors.md).
