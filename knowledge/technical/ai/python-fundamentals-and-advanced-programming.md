+++
title = "Python Fundamentals and Advanced Programming"
source = "https://docs.python.org/3.12/reference/datamodel.html"
version = "Python 3.12; runtime details are identified as CPython-specific"
verified = "2026-12-09"
+++

# Python Fundamentals and Advanced Programming

## Object identity, mutation, and hashing

Variables bind names to objects. Assigning a list to another name shares the object, and a shallow copy still shares nested items. Use `is` for identity checks such as `value is None` and `==` for value equality. Dictionary keys and set members require objects whose equality and hash remain stable over their membership. If a custom class compares by mutable fields, avoid making it hashable. Mutable default arguments are evaluated once, so use a factory or initialize the value per call.

## Iterators, generators, and resource boundaries

An iterable can create an iterator; an iterator advances with `next` and can be exhausted. A generator retains its execution state across `yield`, which supports lazy processing of large corpora. Make file and connection ownership explicit with context managers. Catch errors at the layer that can handle them, and preserve the original exception with `raise NewError(...) from error` when translating between layers.

```python
from collections.abc import Iterator
from pathlib import Path

def nonempty_lines(path: Path) -> Iterator[str]:
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if value := line.strip():
                yield value
```

A partially consumed generator can hold the file open. If early termination is expected, explicitly close the iterator or expose the file lifetime as a caller-owned context.

## Protocols, dataclasses, and tests

Use dataclasses for state containers and `Protocol` for structural contracts at dependency boundaries. Type annotations aid static checks, while parsing and coercion still belong at input boundaries. Choose `field(default_factory=list)` so each instance owns its list. Avoid relying on CPython-specific reference-count cleanup to validate resource lifetime. Test independent mutable instances, exhausted iterator reuse, malformed input, and cleanup when iteration raises.
