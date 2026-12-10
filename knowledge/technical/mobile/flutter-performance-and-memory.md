+++
title = "Flutter Performance and Memory Management"
source = "https://docs.flutter.dev/perf/best-practices"
version = "Flutter 3.x and Flutter DevTools"
verified = "2026-12-09"
+++

# Flutter Performance and Memory Management

## Frame budgets and diagnosis

Record a profile-mode trace on representative hardware. A display at 60 Hz allows about 16.7 ms per frame and 120 Hz about 8.3 ms. Inspect UI and raster tracks to distinguish Dart build or layout work from expensive drawing. Use lazy lists, place state subscriptions near the widgets that consume them, and investigate repeated intrinsic layouts or offscreen layers when they appear in the trace. `RepaintBoundary` can isolate expensive repainting, while too many boundaries add layers and may increase memory use.

## Allocation, retention, and native memory

A high allocation rate can cause garbage collection churn even if live heap size stabilizes. A leak retains objects beyond their intended lifetime. Compare DevTools heap snapshots before and after repeated route cycles, inspect retaining paths to listeners and closures, and correlate the Dart heap with external memory for decoded images and platform objects. Decode images near their target pixel size and bound caches by resource cost. Dart garbage collection cannot release a native resource or detach a subscription whose owner still retains it.

## Resource ownership and regression tests

Dispose animation and text controllers, remove listeners, and cancel timers and subscriptions when their owning state ends. Bound resources owned by a native plugin independently of the Dart widget tree. Automate a long scrolling or repeated navigation scenario in profile mode and compare frame percentiles and retained memory against device-specific baselines. A widget test can verify that the disposal path cancels a subscription, while device traces reveal raster and native heap behavior.

See the [Flutter DevTools Memory view](https://docs.flutter.dev/tools/devtools/memory).
