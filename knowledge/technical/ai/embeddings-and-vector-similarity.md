+++
title = "Embeddings and Vector Similarity"
source = "https://huggingface.co/nomic-ai/nomic-embed-text-v1.5"
version = "Nomic Embed Text v1.5; NumPy 2.x vector operations"
verified = "2026-12-09"
+++

# Embeddings and Vector Similarity

## Embedding spaces and task formatting

An embedding maps a document or query to a numerical representation learned for particular objectives. Use the same model revision, dimension, and documented task formatting for both sides. Nomic Embed Text v1.5 uses `search_document: ` and `search_query: ` for retrieval inputs. Generate document embeddings while building the index and query embeddings at search time. Keep the configuration and effective-input hash beside the vectors so incompatible or edited entries can be regenerated selectively.

## Cosine, dot product, and L2

Cosine is the dot product divided by both L2 norms. Pre-normalize document vectors and normalize each query so one matrix-vector product yields cosine scores. For unit vectors, squared L2 distance is `2 - 2 × cosine`, yielding the same ranking with reversed direction. Without normalization, vector magnitude affects dot products. Validate equal dimensions, finite coordinates, and nonzero norms. Approximate nearest neighbor search trades some recall for speed and should be measured against an exact baseline.

## Retrieval validation

Use representative labeled pairs that include rare symbols, paraphrases, and hard negatives. Test identical, orthogonal, and opposite vectors and check deterministic tie handling. Track recall at the available candidate budget and quality by corpus slice. Similarity is a model-dependent ranking score, so calibrate any cutoff on labeled data before relying on it across query types. Verify dimension-reduction and normalization instructions for the chosen model instead of assuming that slicing any vector preserves its semantics.

See [Faiss distance metric behavior](https://github.com/facebookresearch/faiss/wiki/MetricType-and-distances) and [NumPy norm definitions](https://numpy.org/doc/stable/reference/generated/numpy.linalg.norm.html).
