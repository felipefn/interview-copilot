+++
title = "Flutter Platform Channels and Pigeon"
source = "https://docs.flutter.dev/platform-integration/platform-channels"
version = "Flutter 3.x; Pigeon 30.0.x generation behavior"
verified = "2026-12-09"
+++

# Flutter Platform Channels and Pigeon

## Choosing a Flutter-to-host transport

A `MethodChannel` is suitable for a request with one reply. A stable channel name and supported codec connect Dart `invokeMethod` to a Kotlin or Swift handler. Use `EventChannel` for native events observed by a Dart stream, and release the native listener when Dart cancels. A `BasicMessageChannel` is useful if both sides exchange messages using a shared codec. Across each boundary, validate payload types, handle an absent implementation, and map platform errors to the feature's error model.

## Typed contracts with Pigeon

Pigeon takes a Dart schema and generates paired bindings for supported targets. A `@HostApi()` defines calls implemented by the platform and a `@FlutterApi()` defines calls implemented by Flutter. Regenerate both sides with the same pinned Pigeon version and ship them together because generated wire formats can change. Keep generated details internal to the plugin or application. Pigeon reduces codec and naming boilerplate, while runtime permissions and feature availability still need explicit handling.

```dart
import 'package:pigeon/pigeon.dart';

@HostApi()
abstract class BatteryHostApi {
  int? readPercent();
}
```

## MethodChannel request example

A hand-written Dart channel client invokes the same capability through a string contract. The native handler must register the same name and return an integer or a documented error.

```dart
import 'package:flutter/services.dart';

const batteryChannel = MethodChannel('example.app/battery');

Future<int?> readBatteryPercent() {
  return batteryChannel.invokeMethod<int>('readPercent');
}
```

## Threading, errors, and integration tests

Return a single success or error for each call. Execute expensive native work away from the UI thread and dispatch operations requiring UI ownership to the platform's main thread. Avoid exchanging large payloads at animation-frame frequency because repeated serialization can dominate the cost. Test absent plugins, denied permissions, type errors, and event subscribe/cancel sequences. Verify registration and threading on Android and iOS devices because Dart mocks cover the contract without exercising native wiring.

See [Pigeon's supported targets and compatibility guidance](https://pub.dev/packages/pigeon).
