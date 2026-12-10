+++
title = "Transformers and Attention Mechanisms"
source = "https://arxiv.org/abs/1706.03762"
version = "Vaswani et al. (2017); baseline scaled dot-product attention"
verified = "2026-12-09"
+++

# Transformers and Attention Mechanisms

## Queries, keys, values, and masks

A self-attention layer projects each token representation into queries, keys, and values. A query compares with keys to assign a weight to each visible token, then aggregates their values. Scaled dot-product attention computes `softmax(Q Kᵀ / √d_k + mask) V`. The scale limits growth in dot-product magnitude as key dimension increases. A causal mask prevents a decoder token from attending to future positions. A padding mask excludes unused sequence slots, independently of causality.

## Multi-head attention and positional information

Heads learn separate projections and can represent different interactions. Combine head outputs with a learned projection. Residual connections and feed-forward blocks contribute additional computation beyond attention. Position information distinguishes token orders otherwise ambiguous to the attention operation. The original paper used positional encodings and encoder-decoder attention. Modern architectures can use different position mechanisms and share keys and values across heads, so read the target model's architecture when reasoning about limits.

## Cost and correctness tests

Dense attention explicitly computed over a length-`n` sequence has `n²` query-key pairs per head. Memory-efficient kernels can reduce materialization of the score matrix without eliminating the underlying pairwise work. Sparse or local attention can reduce pairs at the cost of which positions interact directly. Verify a tiny attention calculation against a reference, change future tokens to confirm that earlier causal outputs stay fixed, and check that padding cannot influence unpadded outputs. Test masks and numerical stability for the deployed dtype and kernel.
