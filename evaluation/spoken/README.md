# Spoken Answer Refinement

## Causa da contradição sobre `sequential`

Na avaliação Adaptive V1, a resposta descreveu a fila de `sequential` corretamente
e depois atribuiu a ela uma conclusão fora de ordem se uma requisição posterior
fosse mais rápida. O registro daquela geração identifica as seções
*Choosing an EventTransformer* e *Stale requests and cancellation tests* como
fontes incluídas. A primeira distingue fila de sobreposição e limita a política
à inscrição do handler. A segunda separa a substituição do handler do
cancelamento da requisição HTTP. [Resposta arquivada](../adaptive/after.jsonl) · [Evidências](../../knowledge/technical/mobile/bloc-cubit-event-concurrency.md)

A API oficial de `bloc_concurrency` 0.3.0 confirma que `sequential` processa uma
inscrição em ordem, com um handler por vez. Sobreposição e emissões fora de
ordem são possibilidades de `concurrent`. Um handler posterior na mesma fila
não pode sequer iniciar antes de o anterior terminar. Inscrições distintas e
trabalho que o handler iniciou sem aguardar têm outro escopo. A inconsistência
estava na geração. A base, o ranking e a seleção de evidências foram preservados.
O estilo Natural agora orienta o modelo a verificar ordem, sobreposição e
escopo antes de descrever efeitos de concorrência. [`sequential`](https://pub.dev/documentation/bloc_concurrency/latest/bloc_concurrency/sequential.html) · [`concurrent`](https://pub.dev/documentation/bloc_concurrency/latest/bloc_concurrency/concurrent.html)

## Metodologia

- Doze [perguntas inéditas](questions.jsonl), com três básicas, três intermediárias,
  três avançadas e três comportamentais ou compostas. Os [quatro controles](controls.jsonl)
  pedidos foram avaliados separadamente. A rubrica foi escrita antes de gerar.
- Qwen3.5 9B MLX, LM Studio local, API nativa, temperatura zero, reserva de
  384 tokens e o mesmo template com thinking desligado. Perfil Mobile, BM25,
  top-k 5 e estilo Natural. A avaliação não incluiu dados reais de candidato.
- O mesmo runner alimentou cada pergunta no pipeline live, sem áudio e com
  reutilização do modelo em cada rodada. O total inclui preparação e streaming.
  O primeiro conteúdo é medido a partir do início na API.
- As respostas completas, sem edição, e os trechos efetivamente usados no
  prompt estão em [antes](before.jsonl) e [depois](after.jsonl).
- A revisão é qualitativa, feita pela leitura das respostas desta tarefa.
  Precisão, naturalidade e relevância usam 0 a 2. A cobertura conta os critérios
  atendidos. Afirmações profissionais sem suporte são marcadas por resposta.
  Pontuação 2 indica bom atendimento, 1 atendimento parcial e 0 ausência ou
  erro material. A naturalidade foi avaliada por leitura, sem métrica automática
  nem revisão cega. As rodadas são pequenas e sequenciais.

## Resultados

Os trechos técnicos incluídos no prompt foram idênticos nos 16 pares. O resultado de cada caso está em [review.jsonl](review.jsonl), com os critérios atendidos por posição a partir de 1.

| Métrica | 12 novas antes → depois | 4 controles antes → depois |
| --- | ---: | ---: |
| Precisão técnica | 16/24 → 21/24 | 5/8 → 6/8 |
| Naturalidade oral | 13/24 → 17/24 | 5/8 → 7/8 |
| Relevância | 23/24 → 23/24 | 8/8 → 7/8 |
| Cobertura | 24/30 → 25/30 | 9/12 → 12/12 |
| Respostas com alegação profissional sem lastro | 0 → 0 | 1 → 0 |
| Palavras, mediana | 85 → 78,5 | 87 → 87 |
| Primeiro conteúdo, mediana | 3,62 s → 3,24 s | 2,16 s → 1,76 s |
| Geração, mediana | 5,64 s → 5,32 s | 4,76 s → 4,30 s |
| Ponta a ponta, mediana | 5,69 s → 5,37 s | 4,79 s → 4,33 s |

### Amostra inédita por pergunta

| Caso | Cobertura antes → depois | Observação |
| --- | ---: | --- |
| Widget | 1 → 2 | A definição inicial confundiu widget e UI nativa. A nova corrigiu a representação, mas acrescentou código compartilhado, fora da pergunta. |
| Dart Future | 1 → 0 | A versão curta deixou de mencionar a conclusão com erro e continuou sem explicar a suspensão pela espera. |
| Git rebase | 2 → 2 | Ambas acertam o replay e os novos IDs, com linearidade apresentada de forma genérica demais. |
| Pigeon | 2 → 2 | A nova apresenta MethodChannel como request-reply e descreve bindings gerados. A linguagem ainda é densa. |
| Dependências | 1 → 2 | A nova inclui a injeção do port e mantém a substituição da implementação. |
| Teste de animação | 1 → 2 | A nova explica o timeout e propõe pumps controlados para a asserção, sem relatar uso passado. |
| Fila sequential | 2 → 2 | A fila única está correta nos dois casos. A nova deveria dizer que inscrições distintas podem sobrepor-se e não explicita trabalho iniciado sem await. |
| Outbox e idempotência | 2 → 2 | A nova deixa claro que a confirmação fecha o outbox e que o ID viaja com a tentativa. A atomicidade da deduplicação ou a devolução do resultado anterior permanece implícita. |
| Jank a 120 Hz | 3 → 3 | A nova mantém 8,3 ms e os trilhos UI/raster, com menos digressão sobre integração nativa. |
| Rollback | 3 → 3 | Ambas hipotéticas. A nova dá passos observáveis para verificar a recuperação. |
| Acessibilidade | 3 → 3 | Ambas cobrem motivação, testes e dificuldade, no condicional. A nova ainda usa formulações longas. |
| Permissões Android | 3 → 2 | A nova preserva o Activity atual e o teste Android, mas omite a asserção do estado de negação no Flutter. |

As lacunas em Future e em permissões Android mostram que a concisão pode retirar
uma parte da resposta. O caso de `sequential` manteve a ordem correta e ainda
carece da ressalva sobre trabalho não aguardado. No controle Flutter, a
resposta ficou mais longa. Com uma amostra pequena e sem ordem aleatória entre
as rodadas, a diferença de latência é descritiva. As instruções do prompt e a
reformulação local reduzem erros observados, mas não garantem fundamentação
em todo turno.

## Controles com respostas completas

### What is Flutter, and why is it used?

**Antes**

> Flutter is Google's open-source framework that enables developers to build user interfaces for mobile, web, and desktop using a single shared Dart codebase. Teams adopt it primarily to compose screens from reusable widgets, which allows them to deliver features across multiple platforms without maintaining separate implementations for each one.

**Depois**

> Flutter is Google's open-source toolkit for building cross-platform user interfaces for mobile, web, and desktop from a single shared Dart codebase. Teams use it to compose screens from widgets that describe the current UI state, which allows them to deliver features across multiple platforms without maintaining separate implementations for each. While Flutter renders its own widgets, it still integrates with native platform APIs through plugins or specific code when necessary to handle permissions, accessibility, and input.

### What's the difference between Bloc and Cubit, and when would you choose each?

**Antes**

> A Cubit is a simplified state manager that exposes an `emit` method, making it ideal for straightforward flows like tab selection where the caller and state transitions are simple. In contrast, a BLoC receives typed events through `add` and dispatches them via registered handlers, which creates a clear event boundary that makes tracing intent sources easier. I would choose a Cubit when the logic is linear and simple, reserving BLoC for complex scenarios requiring multiple event handlers or explicit state modeling.

**Depois**

> A Cubit exposes `emit` methods to transition between states, making it ideal for simple flows like tab selection where callers and transitions are straightforward. In contrast, a Bloc receives typed events via `add` and dispatches them through registered `on<E>` handlers, which clarifies intent sources and allows configurable event transformers. I'd choose a Cubit for isolated state management with minimal complexity, while I'd select a Bloc when tracing event boundaries or handling complex concurrency logic is required.

### How would you implement offline synchronization, and how would you handle conflicts?

**Antes**

> I would implement offline synchronization by observing a local database through the repository pattern, ensuring that screen updates trigger immediate refreshes while exposing freshness and pending states to distinguish stale data from sync failures. For offline edits, I would commit local mutations alongside an outbox operation with a persistent ID within the same transaction to guarantee durability even if the process terminates.
>
> Regarding conflict resolution, I would rely on application-defined rules since Flutter's architecture does not provide built-in synchronization logic, meaning the strategy must be tailored to specific business requirements rather than a generic algorithm. I would replay these outbox entries according to strict entity ordering rules and apply acknowledgements atomically, marking the entry complete only after a successful server response to prevent data loss.

**Depois**

> I would implement offline synchronization using an offline-first architecture where the app observes a local database through a repository. For durable writes, I commit the local mutation and an outbox operation with a persistent ID in the same transaction to ensure survival during process termination. The system exposes freshness and pending states so users can distinguish between stale but usable results and sync failures.
>
> Regarding conflicts, I detect them by comparing the mutation's expected version with the server's current version before applying changes. If versions match, I apply the mutation; if they differ, I surface a conflict for manual resolution rather than attempting automatic merging.

### I saw that you integrated native SDKs into Flutter. Could you explain why you did that, how you implemented it, and what challenges you faced?

**Antes**

> I integrated native SDKs primarily to access device-specific features like battery status or camera controls that are unavailable through the Flutter engine, ensuring a seamless user experience without compromising app performance. I implemented these integrations using Platform Channels for direct communication or Pigeon to generate type-safe bindings, which significantly reduced boilerplate code and minimized runtime errors caused by mismatched data structures. The main challenges involved managing asynchronous callbacks across the Dart and native layers, handling platform-specific permission requests explicitly, and ensuring that generated code remained synchronized when updating the plugin or application versions.

**Depois**

> I’d start by identifying native features unavailable in the Dart engine, such as low-level battery access or custom UI components, to justify integration. I’d implement this using Platform Channels for untyped communication or Pigeon if the contract allows, as Pigeon generates type-safe bindings that reduce boilerplate and prevent runtime errors. I’d expect challenges around maintaining version parity between the Dart side and native plugins, since regenerating code with mismatched Pigeon versions breaks the wire format. I’d also anticipate handling runtime permission requests and feature availability checks explicitly, as Pigeon does not automate these platform-specific concerns.

## Reproduzir

```bash
IC_LMSTUDIO_MODEL=qwen3.5-9b-mlx IC_DISABLE_THINKING=0 IC_TEMPERATURE=0 IC_MAX_TOKENS=384 \
  uv run python evaluation/spoken/run.py /tmp/spoken-refinement.jsonl
uv run interview-copilot live --profile mobile --answer-style natural
```
