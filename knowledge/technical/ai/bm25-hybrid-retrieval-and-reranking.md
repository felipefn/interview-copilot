+++
title = "Retrieval, BM25, Hybrid Search, and Reranking"
source = "https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf#page=1"
version = "BM25 (Robertson and Zaragoza, 2009); Reciprocal Rank Fusion (2009); BERT reranking (2019)"
verified = "2026-12-09"
+++

# Retrieval, BM25, Hybrid Search, and Reranking

## Candidate generation and lexical ranking

BM25 scores terms using inverse document frequency, term-frequency saturation, and document-length normalization. `k1` controls saturation and `b` controls length normalization. Preserve identifiers such as `MethodChannel` along with useful component tokens when designing a technical corpus analyzer. A dense retriever can recover conceptual matches where terms differ. Apply access or profile rules to candidate selection so unrelated chunks cannot consume the limited candidate budget.

## Rank fusion and cross-encoder reranking

Reciprocal Rank Fusion sums `1 / (k + rank)` for each appearance in input rankings, using ranks from one and no contribution for a missing ID. Deduplicate by stable chunk identity. Fusion avoids adding scores from incompatible scales, while discarding information about score gaps. A cross-encoder scores the query and passage together for greater context sensitivity. Run it on a bounded candidate pool, because pairwise scoring per candidate is typically more expensive than comparing stored vectors.

## Evaluation and failure cases

Measure first-stage recall@k, then MRR or nDCG on final rankings and tail latency across the full path. The reranker can only promote evidence included in the candidate pool. Compare lexical, dense, fused, and reranked variants on identifier-heavy queries, paraphrases, and ambiguous requests. Test one-sided results, missing scores, stable deduplication, and ties. Log the ranks through stages so low candidate recall can be distinguished from incorrect reranker ordering.

See [Robertson and Zaragoza's BM25 paper](https://www.ccs.neu.edu/home/vip/teach/IRcourse/IR_surveys/robertson_foundations.pdf#page=3) and [the BERT passage reranking paper](https://arxiv.org/abs/1901.04085).
