+++
title = "LLM Inference, Tokenization, and Context Windows"
source = "https://huggingface.co/docs/transformers/main/en/kv_cache"
version = "Transformers API examples depend on the pinned release; concepts apply to autoregressive decoder models"
verified = "2026-12-09"
+++

# LLM Inference, Tokenization, and Context Windows

## Token budgets and chat templates

A tokenizer maps text to model-specific token IDs and adds special markers according to its configuration. Subword tokenizers can encode identifiers, whitespace, and different languages at very different rates. Apply the serving model's chat template before counting tokens. Include system text, tool schemas, history, retrieved passages, and a reserved generation budget. A supported maximum input length and the practical quality of long-context retrieval can differ. Trim using complete messages and evidence priorities when possible.

## Prefill, decoding, and KV cache

Prefill computes representations for the prompt and populates the attention key/value cache. Autoregressive decoding predicts the next token, appends it, and repeats until a stop condition or budget. A KV cache avoids recomputing previous keys and values, while storing them consumes memory that scales with cached tokens, layers, key/value heads, and dtype. Batching may improve throughput while adding queue delay to individual requests. Cache quantization or offloading changes memory, bandwidth, and possibly quality.

## Measuring inference and testing limits

Measure queue time, prompt length, time to first generated token, time to first visible token, and steady-state decode rate. Warm and cold measurements reveal different bottlenecks. Verify the backend's chat template, context limit, sampling options, and completion budget rather than assuming options transfer across servers. Test boundary lengths with a real tokenizer, multi-byte streams across chunk boundaries, custom stop sequences, and cancellation that releases server work. Treat tokenizer and model checkpoint as jointly versioned artifacts.

See the [Transformers tokenizer guide](https://huggingface.co/docs/transformers/main/en/tokenizer_summary).
