+++
title = "Mobile state ownership"
source = "fixture://mobile/lifecycle"
version = "1.2"
+++
# Flutter lifecycle

Assign an owner before creating a subscription.

## Disposal

Cancel the subscription when its owner leaves the widget tree.

```dart
subscription.cancel();
```
