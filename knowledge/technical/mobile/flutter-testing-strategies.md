+++
title = "Flutter Testing Strategies"
source = "https://docs.flutter.dev/testing/overview"
version = "Flutter 3.x; flutter_test and integration_test from the Flutter SDK"
verified = "2026-12-09"
+++

# Flutter Testing Strategies

## Placing tests across Flutter layers

Dart unit tests cover rules, repository mappings, and view-model transitions without rendering. Widget tests build small trees with `WidgetTester` and verify UI behavior, semantics, and navigation intent. Use `integration_test` for high-value journeys in the real app and verify actual plugin registration on target platforms. Native system UI such as permission dialogs may require platform-specific instrumentation. A fake for the repository is useful in UI tests, while a repository integration test should exercise actual serialization and the local store.

## Controlling frames and assets

Use `pump` to advance the widget clock to a meaningful point and observe intermediate loading or error frames. `pumpAndSettle` is appropriate when all scheduled frames will end, and can time out on an indeterminate animation. Keep golden tests focused and pin fonts, device dimensions, pixel ratio, theme, and rendering environment when using them to detect visual regressions. Use semantic finders for user-facing behavior and stable keys where text or localization is intentionally variable.

## Testing failure paths and side effects

Drive a repository fake that returns loading, success, and failure in a predictable order. Assert that disabled buttons block duplicates, retried work occurs once, and route disposal prevents a stale response from updating a former screen. Test accessibility with semantics and target-size checks. Use configuration-specific integration runs for flows involving permissions, offline data, and platform navigation. Track flaky tests as defects in the system or test harness and remove fixed sleeps in favor of controlled clocks and explicit state changes.

See the [Flutter Compass layer-testing case study](https://docs.flutter.dev/app-architecture/case-study/testing).
