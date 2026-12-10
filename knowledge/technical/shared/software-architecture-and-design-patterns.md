+++
title = "Software Architecture and Design Patterns"
source = "https://martinfowler.com/bliki/BoundedContext.html"
version = "Language-independent architecture and GoF patterns"
verified = "2026-12-09"
+++

# Software Architecture and Design Patterns

## Modules, bounded contexts, and deployability

Split code around a capability and the invariants its owners change together. Within a bounded context, a term such as customer has one model and a clear meaning. Translate across contexts when another team means something different by the same word. A modular monolith can preserve those boundaries within one deployable unit. Independent services help when release cadence, scaling, or failure isolation justify operational costs. Use dependency checks and module-level tests to enforce rules before considering a network boundary.

## Selecting a design pattern

Use Strategy when a policy has interchangeable algorithms, such as selecting a shipping price calculation. An Adapter translates an external shape into a local contract, for example converting a vendor's errors into application failures. A Decorator wraps the same contract to add behavior, such as metering requests. Observer distributes changes to interested consumers and requires a listener lifetime policy. Document which concrete problem the pattern solves and how callers know where the behavior lives.

## Evolving architecture and testing boundaries

Start with stable interfaces at boundaries and concrete implementations where there is one behavior. Overusing abstractions can couple modules to ineffective generic contracts. Beware of a feature change that repeatedly touches supposedly independent modules. Record significant design decisions along with rejected alternatives and evidence for revisiting them. Test public module contracts, prohibit disallowed imports in CI, and use migration or compatibility tests when a boundary carries persisted data.
