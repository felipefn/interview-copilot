+++
title = "RAG Architecture, Ingestion, and Chunking"
source = "https://arxiv.org/abs/2005.11401"
version = "Lewis et al. (2020); Elasticsearch 8.19 for a documented chunking example"
verified = "2026-12-09"
+++

# RAG Architecture, Ingestion, and Chunking

## Separating ingestion and serving

An offline ingestion job parses authoritative sources, records heading structure and provenance, and builds searchable passages. Online serving retrieves relevant authorized passages, packs them under the generator's token budget, and asks the model to answer with an evidence trail. Deduplicate equivalent passages and preserve document ID, section, source version, stable chunk identity, and permissions. When a source is deleted or replaced, update the index so retrieval cannot return orphaned evidence.

## Chunking by structure and task

Start with headings, paragraphs, tables, and fenced code. Preserve a function together with its explanation when practical. Attach the heading path or selected parent context to a passage that otherwise lacks a subject. Use the embedding model's tokenizer to enforce any hard input limit. Short passages favor precise matching and may lose caveats. Long passages carry more context while competing for prompt space. Use overlap selectively when a boundary severs an argument, and collapse repeated evidence at assembly time.

## Integrity and evaluation tests

Test heading ancestry, code fences, Unicode, duplicate pages, malformed inputs, and stable identifiers. Record which source version each passage belongs to and verify that metadata filters are applied consistently after updates. Evaluate source coverage, retrieval recall, evidence support, and cases with no trusted answer separately. A length sweep on fixed evaluation queries can expose context loss and duplication. Avoid choosing chunk size solely by the number of generated chunks.

See [Elasticsearch 8.19 semantic text chunking](https://www.elastic.co/guide/en/elasticsearch/reference/8.19/semantic-text.html) for a version-specific implementation.
