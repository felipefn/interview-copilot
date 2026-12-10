+++
title = "SOLID and Dependency Inversion"
source = "https://blog.cleancoder.com/uncle-bob/2020/10/18/Solid-Relevance.html"
version = "SOLID principles and constructor injection (language-independent)"
verified = "2026-12-09"
+++

# SOLID and Dependency Inversion

## SOLID as checks on change

Single responsibility groups code around the same reasons to change. Open/closed encourages stable extension points when variation is understood. Liskov substitution requires any implementation to preserve the caller's behavioral contract, including preconditions, postconditions, and failure semantics. Interface segregation keeps clients from depending on operations they do not need. Dependency inversion keeps policy independent of infrastructure details by making both depend on an abstraction defined around the policy's needs.

## Policy ownership and constructor injection

For invoice reminders, the application defines a `ReminderSender` contract in terms of an eligible reminder and a delivery result. An SMTP adapter implements the contract and handles transport settings. Startup code constructs the adapter and passes it into the reminder policy through the constructor. An in-memory implementation can exercise the same interface in a test. Dependency injection supplies the implementation, while dependency inversion determines which layer owns the contract and the import direction.

## Trade-offs and contract tests

Keep direct dependencies where boundaries are stable and adaptation would obscure simple code. Introduce a port when a policy needs to evolve independently of an external API, or when several implementations share meaningful behavior. Avoid one interface per class by habit and keep transport-specific methods out of domain ports. Run a common contract suite against each adapter to verify error mapping, durability expectations, and behavior under repeated calls. A stub that accepts cases the real adapter rejects is a substitution defect.

See [Fowler's account of dependency injection](https://martinfowler.com/articles/injection.html).
