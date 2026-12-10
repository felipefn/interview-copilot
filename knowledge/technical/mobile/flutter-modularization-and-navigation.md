+++
title = "Flutter Modularization and Navigation"
source = "https://docs.flutter.dev/ui/navigation"
version = "Flutter 3.x; Router API; go_router API is package-version dependent"
verified = "2026-12-09"
+++

# Flutter Modularization and Navigation

## Feature package boundaries

Start with feature directories in one app. Introduce Dart packages when enforcement of import boundaries, reuse across apps, or ownership justifies the build and release overhead. Public libraries expose screen factories, route entry points, or small domain contracts. Keep implementation details internal, and make the app own dependency wiring and shared routing. Check the package graph for cycles. A broad shared package that accumulates unrelated feature types makes independent changes harder.

## Navigation state and deep links

Imperative `Navigator.push` and `pop` suit local, temporary transitions. A `Router`-based configuration models navigation as state and is useful for deep links, browser history, and nested navigation. Give each tab its own stack if back navigation should preserve local history. Reconstruct destination state from stable URL parameters because a cold deep link lacks in-memory arguments. Hold navigation through authentication readiness and redirect to the original validated route after login. Keep redirect rules terminating and explicit for unknown routes and expired sessions.

## Route contracts and tests

Treat route paths, parameters, and restoration behavior as public contracts. Keep one integration point for routes that span features and use package-local routes within a feature. Test initial locations with missing or malformed IDs, deep links after app termination, cross-tab back behavior, and session expiry during a redirect. `go_router` can implement the graph. Verify redirect, shell routes, and restoration APIs against the pinned release before adopting examples.

See [Flutter package development](https://docs.flutter.dev/packages-and-plugins/developing-packages) and [go_router API docs](https://pub.dev/documentation/go_router/latest/).
