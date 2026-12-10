+++
title = "Flutter Clean Architecture and Dependency Injection"
source = "https://docs.flutter.dev/app-architecture/recommendations"
version = "Flutter 3.x and Dart 3.x"
verified = "2026-12-09"
+++

# Flutter Clean Architecture and Dependency Injection

## Dependencies across Flutter layers

Keep widgets responsible for rendering and input. A presentation model converts feature data and failures into UI state. Put application rules such as booking eligibility in a use case once they span repositories or are reused by several screens. Define any repository port the use case needs next to the application or domain code. A data adapter implements the port and translates DTOs, storage fields, and transport failures at the boundary. The Flutter architecture guide describes this domain layer as optional within its MVVM recommendations.

## Constructor injection and object lifetime

Construct concrete services at the app or feature entry point. Pass dependencies through constructors so the same use case works in production and under a test fake. Share a session-scoped repository when screens must observe the same state. Keep route-scoped models and subscriptions short-lived, and give the component that creates them responsibility for disposal.

```dart
abstract interface class BookingRepository {
  Future<bool> hasCapacity(String tripId);
}

final class CheckTripAvailability {
  const CheckTripAvailability(this.repository);

  final BookingRepository repository;
  Future<bool> call(String tripId) => repository.hasCapacity(tripId);
}
```

`abstract interface class` is Dart 3 syntax. The repository API models the data the rule needs and keeps the transport format out of presentation code.

## Architectural costs and tests

A use case that only forwards one repository call adds indirection. Start with a clear view model and data boundary, then extract rules that justify an independent contract. Avoid service locator calls inside domain code because they make object requirements and test setup implicit. Unit-test rules against repository fakes, integration-test DTO mapping and error translation, and run a widget test using the real composition path to catch missing wiring.

Further reading in the [Flutter architecture overview](https://docs.flutter.dev/app-architecture).
