# Adaptive Conversational Intelligence V1

## Detecção

O replay do detector anterior rejeitou `One, what is Flutter…?`,
`Two, what is Dart…?`, `First,`, `Second,` e `Next question.`. Os padrões
estavam ancorados no início da fala e não reconheciam os prefixos. Sem prefixo,
o mesmo texto chegava à decisão de pergunta. Nesse caminho, o SwiftUI recebia
apenas a transcrição. A deduplicação por segmento e o reset estavam funcionando.

Havia uma segunda lacuna no modo automático. Perguntas identificadas durante
uma geração ficavam visíveis, mas aguardavam Enter. A regra nova mantém uma vaga
pendente, informa a substituição e dispara a pergunta mais recente quando o
gerador fica livre. O cancelamento encerra somente a geração solicitada.

A [captura real do replay](audio-replay.jsonl) mostra `g1` para Flutter,
duas afirmações intermediárias, `g2` para Dart e encerramento na mesma sessão.
O arquivo conserva os eventos selecionados de transcrição final e geração.
Os testes incluem reordenação, revisões, retóricas, turnos incompletos
e substituição de pergunta durante streaming.

## Geração e retrieval

Foram feitas cinco comparações pareadas no Qwen3.5 9B MLX, LM Studio local
no backend nativo, temperatura 0, limite de 384 tokens, thinking desativado
pelo template local, perfil Mobile, BM25 e top-k 5. Cada rodada reutilizou
o modelo aberto. Os [critérios](questions.jsonl) foram registrados antes
da primeira geração. Nenhum currículo foi fornecido.

A cobertura abaixo resulta da leitura das respostas contra a rubrica,
com erros técnicos registrados à parte. A naturalidade e a relevância foram
avaliadas por leitura qualitativa nesta tarefa. A avaliação é exploratória,
com poucas perguntas e sem revisão cega ou leitura em voz alta. Tempos em
milissegundos incluem o pipeline live da preparação à saída observável.

| Caso | Critérios | Chunks usados | Palavras | Primeiro conteúdo | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flutter | 2/2 → 2/2 | 5 → 1 | 179 → 50 | 3649 → 2233 | 8308 → 3518 |
| Dart | 1/2 → 2/2 | 5 → 1 | 183 → 43 | 3635 → 2232 | 8354 → 3329 |
| Migração | 2/4 → 3/4 | 5 → 0 | 195 → 135 | 3827 → 1262 | 8960 → 4249 |
| Concorrência | 2/3 → 3/3 | 5 → 2 | 188 → 115 | 3839 → 2960 | 9047 → 5880 |
| Offline e testes | 3/3 → 3/3 | 5 → 3 | 195 → 128 | 3680 → 3155 | 8680 → 6247 |

As medianas passaram de 188 para 115 palavras, de 3,680 para 2,233 segundos
até o primeiro conteúdo e de 8,680 para 4,249 segundos no total. A cobertura
dos critérios passou de 10/14 para 13/14. As duas definições passaram de cinco
chunks para um cada, com uma introdução específica por tecnologia. A pergunta
pessoal ficou sem contexto técnico filtrado e sem experiência confirmada.
A comparação de estratégias de concorrência passou a incluir a seção
que esclarece o que acontece com a requisição HTTP.

- **Flutter** — A abertura antiga soa ensaiada e acrescenta garantias e detalhes alheios à definição. A nova responde em duas frases.
- **Dart** — A nova define a linguagem e distingue o ciclo de desenvolvimento via hot reload dos builds nativos otimizados.
- **Migração** — A antiga inventa a experiência e menciona uma ferramenta imprópria. A nova usa uma hipótese e cobre os desafios, mas comenta os registros e exagera o reaproveitamento imediato de Dart pelo app Kotlin.
- **Concorrência** — A antiga afirma que o HTTP é abortado automaticamente. A nova reconhece a possibilidade de requisições tardias, mas termina com uma afirmação contraditória sobre a ordem de conclusão de `sequential`.
- **Offline e testes** — A nova separa a solução dos testes após reinício e mantém o outbox e a recuperação. O vocabulário de implementação permanece denso.

As respostas e fontes completas estão em [antes](before.jsonl) e
[depois](after.jsonl). O conjunto inclui amostras reais de [Talking Points](talking-points.jsonl)
e [Detailed](detailed.jsonl). Os primeiros resultados durante o refinamento foram
usados para identificar falhas de estilo e seleção. Portanto estes números são
de desenvolvimento e servem para comparação descritiva.

## Exemplo completo de Flutter

**Antes**

> Flutter is a cross-platform UI framework that compiles Dart code into native ARM binaries, enabling consistent rendering across iOS and Android without relying on a web view. As a Senior Mobile Engineer, I leverage it primarily to accelerate time-to-market while maintaining high performance through its Skia/Impeller rendering engine and hot reload capabilities.
>
> Architecturally, I treat the framework as a composite of a Dart presentation layer and native platform channels. For complex animations or heavy computations, I isolate logic on background isolates to prevent main thread jank, ensuring 60 FPS. When integrating with native features like biometrics or push notifications, I prefer Pigeon over manual Platform Channels to generate type-safe bindings in both Swift and Kotlin, reducing boilerplate and runtime errors.
>
> However, I acknowledge that Flutter's widget tree can introduce memory overhead compared to native widgets. In production, I rigorously audit heap snapshots and binding contexts using DevTools to prevent leaks, especially when managing long-lived subscriptions or large image assets. This hybrid approach balances rapid iteration with the strict performance and lifecycle constraints required for native mobile applications.

**Depois**

> Flutter is Google's open-source framework that enables developers to build user interfaces for mobile, web, and desktop using a single shared Dart codebase. Teams adopt it primarily to compose screens from reusable widgets, which allows them to deliver features across multiple platforms without maintaining separate implementations for each one.

## Reproduzir

```bash
IC_LMSTUDIO_MODEL=qwen3.5-9b-mlx IC_DISABLE_THINKING=0 IC_TEMPERATURE=0 IC_MAX_TOKENS=384 \
  uv run python evaluation/adaptive/run.py /tmp/adaptive-natural.jsonl
uv run interview-copilot live --profile mobile --auto-question --answer-style natural
```

As regras de relevância usam o assunto no título e na seção, termos corroborados
no conteúdo, deduplicação e distribuição entre intenções antes do empacotamento.
Um conceito sem cobertura pode ficar sem evidência. As regras dependem do
vocabulário explícito, podem perder paráfrases e não tornam correta uma
resposta que recebeu fontes. Uma pausa longa pode terminar um turno antes
de uma continuação que ainda não apareceu na transcrição.
