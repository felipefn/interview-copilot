# Correção pontual do Adaptive RAG V2

O V2 corrigido inclui novamente as passagens esperadas de `mobile-07` e `mobile-09`. Também incluiu uma passagem pertinente de deep links em `mobile-01`, que produzia contexto vazio nas duas versões anteriores. Essas foram as únicas três mudanças no contexto efetivo em 49 perguntas com BM25 e 11 replays adicionais com Hybrid padrão. A cobertura Mobile passou de **12/19 no V1 para 11/19 no V2 original e 14/19 com a correção**. [Replay BM25](selection-bm25.json) · [Replay Hybrid](selection-hybrid.json)

## Causa e correção

A decisão de buscar já acionava retrieval nos dois casos. O pool trazia a passagem esperada na primeira posição em `mobile-07` e na terceira em `mobile-09`. O V2 original as marcava como `insufficient_question_support` antes do Context Builder. O V2 corrigido usa o mesmo pool e inclui ambas integralmente dentro do orçamento. [Análise anterior](../output-format/REPORT.md) · [Replay BM25](selection-bm25.json)

- Em `mobile-07`, a pergunta usa *window* e *setup*, enquanto a passagem usa *scene* e *launch*. A última intenção casa com `process` no corpo e no título da seção. A regra original exigia uma segunda âncora distinta para corroborar esse apoio. A seção Android sobre lifetime do processo também aparecia entre os candidatos, em segundo lugar. [Passagem iOS](../../knowledge/technical/mobile/ios-lifecycle-and-native-integration.md) · [Passagem Android](../../knowledge/technical/mobile/android-lifecycle-and-native-integration.md)
- Em `mobile-09`, a passagem casa com `object` na primeira intenção e `listener` na segunda. O V2 original exigia dois termos na mesma intenção, corroboração ou três termos somados entre intenções. Os dois termos pertinentes ocorrem na mesma frase sobre snapshots, caminhos de retenção e listeners. A passagem iOS sobre integração Swift também tem âncoras de ambas as intenções, mas em frases diferentes. Os dois trechos de fundamentos que entravam no V1 eram periféricos. [Passagens sobre memória](../../knowledge/technical/mobile/flutter-performance-and-memory.md) · [Passagem sobre integração Swift](../../knowledge/technical/mobile/ios-lifecycle-and-native-integration.md)

A mudança de produção acrescenta um único caminho na seleção, executado se o V2 deixa uma pergunta com múltiplas intenções técnicas sem nenhum trecho. Entre os três primeiros candidatos do pool, uma mesma frase pode estabelecer apoio a duas intenções com termos específicos distintos. Para o primeiro candidato, também se aceita uma âncora no corpo e na seção específica, corroborada por uma âncora distinta de outra intenção no cabeçalho. Nesse segundo caso, o Inspector atribui cobertura somente à intenção sustentada pelo corpo. O caminho retorna no máximo um trecho e mantém os mesmos limites de cinco vagas e 1.500 tokens técnicos. A ordem de busca, os scores e as regras de empacotamento continuam aplicados como antes. [Implementação](../../src/interview_copilot/rag/adaptive_selection.py) · [Testes](../../tests/test_adaptive_selection.py)

## Comparação determinística

O replay reutiliza a preparação Live com Inspector ativo e tokenizador estimado. Os 49 casos BM25 incluem 30 do golden dev e 19 da regressão conhecida/de desenvolvimento. As 11 perguntas Hybrid foram repetidas com o modelo local de embeddings Nomic e um índice SQLite temporário. Foram 12 repetições aquecidas em BM25 e nove em Hybrid, com rotação das três condições. Para reproduzir o V2 original, o executor desativa apenas a nova regra dentro do replay. Verifiquei que as passagens incluídas por V1 e V2 original correspondem aos artefatos anteriores, e que o pool ordenado é idêntico entre as duas condições V2 em todos os casos. Os splits finais e reservados ficaram fora. Houve **zero chamadas de geração de texto**. [Executor](replay.py) · [Matriz anterior](../adaptive-rag-v2/REPORT.md)

Cada célula segue a ordem **V1 → V2 original → V2 corrigido**. A cobertura conta os rótulos positivos por seção que chegam ao contexto efetivo. O denominador de perguntas avalia os nove casos respondíveis no golden dev de cada perfil.

| Golden dev | Seções pertinentes incluídas | Perguntas com acerto | Contextos vazios | Passagens incluídas |
| --- | ---: | ---: | ---: | ---: |
| Mobile · BM25 | 12/19 → 11/19 → **14/19** | 7/9 → 6/9 → **9/9** | 2 → 4 → **1** | 28 → 17 → 20 |
| AI · BM25 | 9/19 → 11/19 → 11/19 | 7/9 → 7/9 → 7/9 | 3 → 1 → 1 | 18 → 22 → 22 |
| Hybrid · BM25 | 9/31 → 10/31 → 10/31 | 7/9 → 8/9 → 8/9 | 2 → 1 → 1 | 30 → 31 → 31 |
| Hybrid · BM25 + Nomic | 8/31 → 12/31 → 12/31 | 7/9 → 9/9 → 9/9 | 2 → 1 → 1 | 30 → 30 → 30 |

As três inclusões novas têm relevância 2 no golden. A seção de deep links em `mobile-01` orienta reconstruir o destino de parâmetros persistentes e esperar pela autenticação antes de redirecionar. Em `mobile-07`, a passagem Android ficou de fora. Em `mobile-09`, voltou o trecho sobre caminhos de retenção, sem as três passagens periféricas do V1. O segundo gold de memória, *Resource ownership and regression tests*, continuou fora do pool. O total de seções repetidas dentro de um contexto, medido por caminho e seção, foi zero nas três condições. A anotação histórica é parcial. A revisão de pertinência cobre as três inclusões que mudaram com a correção. [Golden](../retrieval_golden.jsonl) · [Passagem sobre deep links](../../knowledge/technical/mobile/flutter-modularization-and-navigation.md) · [Detalhes por pergunta](selection-bm25.json)

| Caso | Passagens presentes no V2 corrigido | Tokens técnicos estimados |
| --- | --- | ---: |
| `mobile-07` | *Process and scene ownership*, posição 1 no pool | 274 → 0 → **274** |
| `mobile-09` | *Allocation, retention, and native memory*, posição 3 | 1.134 → 0 → **266** |
| `mobile-01` | *Navigation state and deep links*, posição 1 | 0 → 0 → **277** |
| Canais | *Choosing a Flutter-to-host transport* e *MethodChannel request example* | 0 → 546 → 546 |
| Pagamentos | *HTTP resource semantics* | 508 → 264 → 264 |
| Jank | *Frame budgets and diagnosis* e *Isolates for CPU-bound work* | 1.391 → 595 → 595 |

Os três controles BM25 sem evidência continuaram vazios, assim como o controle Hybrid repetido com Nomic e o cenário de desacordo sobre migração. O pedido exclusivamente experiencial de rollback manteve a dispensa de busca técnica do V2. [Replay BM25](selection-bm25.json) · [Replay Hybrid](selection-hybrid.json)

### Tokens e latência

As latências são medianas entre perguntas das medianas aquecidas por pergunta, em milissegundos. Os totais de tokens incluem todos os casos reexecutados de cada perfil e apenas o bloco técnico. A latência Hybrid de busca inclui a consulta local de embeddings. A construção inicial do índice fica fora.

| Perfil e estratégia | Perguntas | Tokens técnicos totais | Busca, ms | Seleção, ms | Empacotamento, ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mobile · BM25 | 27 | 21.366 → 13.429 → 14.246 | 0,079 → 0,078 → 0,078 | 0,385 → 1,424 → 1,418 | 0,677 → 0,316 → 0,313 |
| AI · BM25 | 11 | 5.807 → 7.050 → 7.050 | 0,111 → 0,112 → 0,113 | 0,391 → 1,470 → 1,470 | 0,338 → 0,528 → 0,532 |
| Hybrid · BM25 | 11 | 8.940 → 9.466 → 9.466 | 0,081 → 0,082 → 0,083 | 0,132 → 1,125 → 1,124 | 0,549 → 0,541 → 0,531 |
| Hybrid · BM25 + Nomic | 11 | 9.491 → 9.182 → 9.182 | 11,972 → 12,013 → 12,118 | 0,465 → 2,083 → 1,972 | 0,972 → 1,016 → 0,963 |

O Mobile ganhou 817 tokens nas três respostas recuperadas. Nos três casos, a mediana de seleção versus V2 original aumentou entre 0,10 e 0,56 ms. A mediana por perfil ficou praticamente estável. O maior bloco V2 corrigido teve 1.403 tokens em BM25 e 1.349 no Hybrid padrão. [Replay BM25](selection-bm25.json) · [Replay Hybrid](selection-hybrid.json)

## Testes, arquivos e limitações

- **232 testes Python**, **43 Swift App** e **6 Swift Capture** aprovados, totalizando **281**. Os dois novos testes usam cenários independentes do corpus. Cobrem suporte na mesma frase, rejeição de âncoras espalhadas, escopo dos três primeiros candidatos, corroboração por seção no primeiro resultado e a atribuição restrita de cobertura. O teste Swift App opt-in com áudio e Qwen ficou fora da execução porque solicita novas gerações.
- A recuperação depende do pool. O caminho por frase usa coincidência lexical e limites simples de frase. O caminho por seção usa a qualidade do primeiro colocado como sinal adicional. Ambos podem perder paráfrases ou admitir coincidências fora desta amostra. Antecedentes profissionais, prompts e respostas do modelo ficaram fora desta avaliação de seleção.
- Arquivo de produção alterado em [adaptive_selection.py](../../src/interview_copilot/rag/adaptive_selection.py). Testes em [test_adaptive_selection.py](../../tests/test_adaptive_selection.py). Os [artefatos desta etapa](.) guardam o executor e a comparação por pergunta. Os artefatos das avaliações anteriores foram preservados.
