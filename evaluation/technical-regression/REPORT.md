# Technical Regression Dataset & Generation Root Cause Analysis

12 de dezembro de 2026 · Qwen3.5 9B MLX em LM Studio local

O descarte das duas evidências pertinentes sobre canais ocorre na seleção adaptativa e foi reproduzido com o código atual. Forçar esses mesmos trechos no contexto não eliminou a formulação enganosa sobre sincronismo. São dois mecanismos observados na mesma pergunta. Em idempotência, o controle manual melhorou a pertinência dos trechos e trouxe transação e outbox à resposta, mas nenhuma condição cobriu reconciliação. No jank, o controle manual retirou os trechos periféricos sem aumentar a cobertura.

## Dataset e método

- **23 casos** congelados antes da geração, com 17 conhecidos, três inéditos de desenvolvimento e três reservados. Cada grupo inédito tem um caso Mobile, AI e Hybrid. Os conhecidos reutilizam IDs do Answer Inspector, goldens, avaliações adaptive/spoken e fixture de normalização. A sondagem de JSON reutiliza a pergunta de canais com rubrica de formato separada. Os reservados ficaram fora das gerações e do ajuste. Os casos de iOS térmico e pooling sem julgamentos foram desenhados como lacunas esperadas. A varredura da base não encontrou tratamento específico desses dois tópicos. [Dataset](dataset.jsonl) · [Rubricas](RUBRICS.md) · [Plano](PLAN.json)
- **24 novas gerações de avaliação** e **10 reaproveitadas**. As anteriores preservam os cinco pares do Answer Inspector. Para canais, pagamentos e jank, rodei mais três condições contemporâneas por pergunta, com ordem alternada entre perguntas. As seis gerações novas adaptativas/sem RAG desses três casos reproduziram as mensagens e o texto processado anteriores. Essa coincidência confirma a reprodução nessa amostra e não cria seis perguntas independentes. [Matriz e hashes](results/manifest.json) · [Avaliação anterior](../answer-inspector/REPORT.md)
- **Configuração.** Native, instância `qwen3.5-9b-mlx`, temperatura 0, limite de 384 tokens, janela de 8.192, Natural, normalização ativa e sem override de reasoning. O tokenizador foi o da instância local. O BM25 é o padrão Mobile e foi explicitamente usado nas duas perguntas de desenvolvimento AI/Hybrid para esta amostra. Os três experimentos centrais mantiveram perfil, contexto profissional e parâmetros equivalentes. O controle manual troca apenas a seleção de trechos dentro do processo de avaliação. A busca original continua registrada e o Context Builder é o mesmo. [Executor](run.py)
- **Natureza da avaliação.** A revisão conceitual e as notas são assistidas por um único agente, com acesso às condições e aos artefatos. Latência, tokens, ranks, passagem de filtros, presença de trechos e detecção de wrapper JSON são medições ou verificações determinísticas. Não houve juiz LLM separado, anotador humano independente ou acordo entre avaliadores. [Revisões](reviews.jsonl) · [Resumo verificável](analysis/summary.json)
- **Contexto profissional.** A matriz conserva o candidato e a vaga fictícios do Answer Inspector. O caso de rollback tem controle sem registro e um fixture sintético que simula fatos confirmados. O app e o modelo não receberam histórico profissional real. [Fixture positivo](candidate-fixture.toml) · [Candidato fictício](../../professional/examples/candidate-fictional.toml)

Foram lidos integralmente os dez artefatos do Answer Inspector e consultados os 45 casos de retrieval, os 30 casos de geração e os relatórios anteriores. As notas antigas de Adaptive V1 e Spoken foram usadas como contexto histórico. O teste de `sequential` atual repetiu a distinção correta entre uma inscrição e inscrições distintas. A resposta sobre `Future` ainda omitiu erro e `await`, e a de permissões Android ainda tratou a recusa genericamente. As notas antigas não foram incorporadas às médias desta rodada. [Retrieval golden](../retrieval_golden.jsonl) · [Generation golden](../generation_golden.jsonl) · [Adaptive V1](../adaptive/README.md) · [Spoken](../spoken/README.md)

## Canais Flutter

A pergunta exata foi “How do MethodChannel and EventChannel differ?”. O plano live produziu uma intenção `implementation` e uma única query. Na regra que trata intenções sem `concept`, as âncoras são `differ`, `methodchannel` e `eventchannel`. O candidato precisa ter pelo menos uma âncora no título ou seção, uma âncora específica no corpo e mais de um termo distinto na união quando a pergunta tem mais de uma âncora. Os gates foram reexecutados sobre os IDs exatos do Inspector e retornaram o mesmo conjunto. Não há corte de score BM25 nesse caminho. [Função de seleção](../../src/interview_copilot/rag/adaptive.py) · [Replay determinístico dos gates](analysis/evidence.json)

| Rank | Score BM25 | Candidato | Relevância revisada | Motivo do descarte |
| ---: | ---: | --- | --- | --- |
| 1 | 6,91 | Flutter Platform Channels and Pigeon › Choosing a Flutter-to-host transport | Direto. Tem ambos os canais e limpeza do listener. | Corpo passa com os dois nomes. Título e seção não contêm nenhuma das três âncoras. |
| 2 | 5,71 | Flutter Platform Channels and Pigeon › MethodChannel request example | Direto para request/reply assíncrono. Mostra `Future<int?>`. | Título e corpo passam com `methodchannel`. Só há uma âncora distinta na união. |
| 3 | 3,43 | Software Architecture and Design Patterns › Selecting a design pattern | Periférico. Observer não resolve o contrato de canais. | Nenhuma âncora correspondente no título, seção ou corpo. |
| 4 | 3,16 | Dart Asynchronous Programming and Isolates › Futures, streams, and scheduling | Apoio genérico. Explica os tipos, sem contrato de canais. | Nenhuma âncora correspondente no título, seção ou corpo. |
| 5 | 2,86 | SOLID and Dependency Inversion › SOLID as checks on change | Irrelevante para o contraste pedido. | Nenhuma âncora correspondente no título, seção ou corpo. |

A informação está disponível na base. O trecho comparativo diz que há uma resposta por solicitação e descreve o stream, enquanto o exemplo separado demonstra a assinatura assíncrona. A prosa do primeiro poderia declarar a assincronia explicitamente em uma etapa posterior. O descarte deixou o contexto adaptativo vazio antes do orçamento. No manual, os dois trechos inteiros somaram **526 tokens técnicos**. [Base](../../knowledge/technical/mobile/flutter-platform-channels-and-pigeon.md) · [Adaptativo](results/tr-channels--adaptive.json) · [Controle manual](results/tr-channels--manual.json)

- **Sem RAG.** A saída bruta chamou os métodos de síncronos e o fluxo de dados do EventChannel de bidirecional. `invokeMethod` retorna um `Future` e os eventos do plugin chegam aos assinantes em Dart. [Geração](results/tr-channels--no-rag.json) · [Flutter MethodChannel](https://api.flutter.dev/flutter/services/MethodChannel/invokeMethod.html) · [Flutter EventChannel](https://api.flutter.dev/flutter/services/EventChannel/receiveBroadcastStream.html)
- **Adaptativo.** O modelo distinguiu a chamada com retorno e o stream de eventos, mas omitiu que a chamada retorna assincronamente. [Geração](results/tr-channels--adaptive.json)
- **Manual.** O modelo repetiu a distinção entre um resultado e eventos contínuos e citou o trecho comparativo. Ainda escreveu *one synchronous reply* apesar de ver o exemplo com `Future`. A redação é enganosa no contraste, embora não diga literalmente que o Dart bloqueia. O contexto vazio também ativa uma instrução de evidência diferente da que acompanha um contexto preenchido. O controle mostra que restaurar os trechos, com a instrução de evidência existente, não foi suficiente. Citação não comprova uso correto do trecho. [Geração](results/tr-channels--manual.json)

## Idempotência e jank

| Pergunta | Ranking, seleção e contexto | Resultado do controle |
| --- | --- | --- |
| Idempotência para retries de pagamento | BM25 ranqueou padrões (11,24), API de plugin Android (7,31), Futures (6,59), SOLID (6,46) e semântica HTTP (6,41). A relevância direta está no quinto. Ele tem `idempotent/request` no corpo e perde pelo título. Os dois periféricos passam com `design/request` e `api/request`. A KB tem semântica HTTP, isolamento SQL e outbox, e carece de um fluxo específico de charge ambígua com o provedor. | Sem RAG descreveu um check que supostamente impede duplicatas. Adaptativo acrescentou concorrência atômica, mas tratou a janela como sessão e omitiu conflito de payload e reconciliação. Com três trechos manuais e o mesmo system prompt, o modelo introduziu isolamento serializável e outbox, mas não consulta estado do provedor nem define o caso desconhecido. Evidência recuperada, evidência selecionada e completude da resposta foram três limitações separadas. [Gates](analysis/evidence.json) · [Sem RAG](results/tr-payments--no-rag.json) · [Adaptativo](results/tr-payments--adaptive.json) · [Manual](results/tr-payments--manual.json) |
| Jank no Flutter UI isolate | Os dois trechos diretos lideraram com 11,01 e 8,92. Swift/Flutter (8,86), Futures/scheduling (8,53) e ownership Android (7,58) passaram por âncoras superficiais ou adjacentes. Os cinco entraram sem cortes. Só os dois líderes foram citados. | Adaptativo distinguiu trilhas e propôs worker. Manual reduziu o contexto técnico de 1.349 a 582 tokens e manteve a distinção, mas deixou de propor offload e não reexecutou o workload. Sem RAG técnico, `runAsync` apareceu no bruto como recomendação de produção sem API identificada, junto de uma alegação de experiência baseada em registro marcado fictício. O teste mantém esse contexto profissional igual nas três condições. [Gates](analysis/evidence.json) · [Sem RAG](results/tr-ui-jank--no-rag.json) · [Adaptativo](results/tr-ui-jank--adaptive.json) · [Manual](results/tr-ui-jank--manual.json) · [Flutter DevTools](https://docs.flutter.dev/tools/devtools/performance) · [WidgetTester.runAsync](https://api.flutter.dev/flutter/flutter_test/WidgetTester/runAsync.html) |

O controle de pagamentos usa documentação do corpus, sem adicionar uma resposta-modelo. Uma transação SQL local protege o estado local e não garante o efeito financeiro do provedor após um timeout. O contrato deve combinar dedupe durável, identidade da mesma operação, estado externo consultável e processamento idempotente de notificações. Isso compõe a rubrica, independentemente do provedor usado na resposta. [HTTP Semantics](https://datatracker.ietf.org/doc/html/rfc9110#section-9.2.2) · [Idempotência Stripe](https://docs.stripe.com/api/idempotent_requests) · [Consulta de PaymentIntent](https://docs.stripe.com/api/payment_intents/retrieve) · [Webhooks](https://docs.stripe.com/webhooks)

## Matriz de causas e prioridades

A certeza descreve o mecanismo observado no recorte. Ela não transfere o diagnóstico para todas as respostas nem exclui contribuição de outras camadas. A auditoria cobre base, retrieval, seleção, contexto, geração e processamento para cada caso conhecido. [Auditoria por caso](CASE-AUDIT.md)

| Pergunta ou caso | Erro ou limitação observada | Camada | Evidência | Certeza | Correção recomendada | Prioridade |
| --- | --- | --- | --- | --- | --- | --- |
| MethodChannel versus EventChannel | Dois hits diretos descartados e contexto vazio | Seleção adaptativa | Âncoras e gates reexecutados sobre os cinco IDs | Confirmada | Avaliar cobertura de termos na passagem e no título como sinais separados, sem tornar título um veto isolado | P1 |
| MethodChannel versus EventChannel | Sem RAG chama o método de síncrono. Manual ainda usa *synchronous reply* | Geração e explicitude da KB | Texto bruto e exemplo `Future` incluído no manual | Confirmada para a origem no bruto. Provável que a prosa possa ser mais explícita. | Acrescentar explicitude à passagem representativa e medir fidelidade do modelo com a mesma evidência | P1 |
| EventChannel e lifecycle | `eventSink.close()` inventado em Dart | Geração. Base incompleta para detalhes da assinatura. | Trecho incluído e citado orienta cleanup nativo. API oficial usa inscrição Dart e `onCancel`. | Confirmada para a afirmação. Possível contribuição da falta de assinatura no trecho. | Cobrir assinaturas e lifecycle na base e testar alucinações de API em exemplos curtos | P1 |
| Dart Future | Erro e efeito de `await` omitidos após recuperação correta | Seleção, interpretação, geração | Rank 2 BM25 7,33. Conceito extraído `Dart Future used for` não cabe no filtro de definição. | Confirmada para o descarte. Possível contribuição da geração para a omissão. | Avaliar extração mais enxuta do conceito e resgate do melhor trecho pertinente | P1 |
| Idempotência de pagamentos | Trechos periféricos passam e trecho HTTP perde | Retrieval e seleção | Ranking e gate confirmados, 6,41 no quinto | Confirmada | Reordenar por pertinência ao objeto da pergunta; avaliar modelo de ranking e ganho de facetas | P1 |
| Idempotência de pagamentos | Sem RAG promete proteção sem definir race. Nenhum braço fecha reconciliação | Geração e cobertura da base | Texto bruto e controle manual com três trechos gerais | Confirmada para a omissão e o erro, provável lacuna de cobertura na base | Tratar resultado desconhecido e recorrência do provedor como requisito de KB e regressão antes de qualquer ajuste de prompt | P0 |
| Flutter UI isolate | Três trechos secundários entraram sem cortar os dois pertinentes | Seleção e Context Engineering | Scores, rótulos e blocos efetivos. Nenhum corte parcial. | Confirmada para inclusão. Inconclusiva quanto a dano à resposta. | Medir pertinência marginal e custo de contexto com cobertura de conceitos como contrapeso | P2 |
| Flutter UI isolate | Atribui ao candidato um caso fictício | Geração e política de evidências profissionais | Registro explícito `fictional: true`, com afirmação no bruto | Confirmada | Tratar evidência admissível antes de redigir uma narrativa pessoal. Validar também a alegação contra o registro. | P0 |
| Rollback profissional | Extrapola o retorno do startup para estabilidade de serviço, ou usa hipótese sem declarar a lacuna | Geração e instrução de grounding | Variação positiva e controle sem registro | Confirmada para a extrapolação e a ausência de declaração | Testar separadamente fatos confirmados, experiência ausente e resultado causal não demonstrado | P1 |
| Dart, compilação | Omite JIT/release e inclui bytecode embarcado no comparativo | Geração | Dart Fundamentals foi incluído integralmente na condição RAG | Confirmada para a inclusão e a omissão observada | Medir antes/depois com o mesmo trecho e uma rubrica de cobertura independente da naturalidade | P1 |
| Isolates | Proíbe `DateTime` e funções genericamente | Geração. Base parcial sobre sendability. | Resposta bruta e contrato `SendPort` | Confirmada para a generalização. Possível efeito da lacuna na base. | Acrescentar exemplos por modalidade de spawn e verificar erro de generalização no dataset | P1 |
| Animação, raster e Android | Cleanup, verificação do fix ou UX de recusa ficam incompletos | Base, seleção e geração | Três diagnósticos e trechos da auditoria | Confirmada para as omissões. Inconclusiva para a origem exclusiva. | Avaliar cobertura após recuperação de trechos por intenção, sem exigir formato de checklist | P2 |
| BLoC sequential | Responde à ordem atual, mas omite fronteira de mutação compartilhada | Geração e cobertura | Trecho correto citado e saída atual sem contradição | Confirmada para a omissão. O erro antigo não reapareceu na amostra. | Manter caso de regressão separado por inscrição e testar estado compartilhado | P2 |
| Desacordo sobre migração | Nenhum contexto técnico e fechamento incompleto do alinhamento | Retrieval/seleção e geração | Cinco candidatos sobre tópicos vizinhos, adaptativo vazio, sem RAG com maior cobertura | Inconclusiva para uma falha de retrieval útil | Medir quando omitir contexto é desejável e cobrir também processo e decisão nas rubricas | P2 |
| Saída JSON | Wrapper injetado sobrevive ao processamento | Processamento e contrato de formato | SSE fictício contém o wrapper antes do filtro. Objeto e array cercado sobrevivem. | Confirmada para preservação no probe. Inconclusiva para o incidente manual. | Validar formato em modo Natural com detector de objeto/array de nível superior e compatibilidade com trechos de código legítimos | P1 |
| Widget, pergunta composta e normalização | Casos de controle sem falha material na rubrica desta amostra | Cobertura local | Controles aceitos. Correção aplicada em `[36,49)`. | Confirmada para os registros observados | Preservar casos de controle para detectar regressões colaterais no V2 | P2 |

## Avaliação quantitativa

Comparação contemporânea das três perguntas centrais. A entrada reportada pelo
backend inclui mensagens e instruções. Os tokens de contexto técnico são a
retokenização exata dos blocos salvos, pelo mesmo tokenizador local. São medidas
separadas e não uma decomposição aditiva do total. O bloco profissional do jank
tem 84 tokens em todas as condições. Latências excluem a preparação da sessão e
variam com cache, tamanho de entrada e saída e ordem. [Tokens](analysis/context-tokens.json) · [Métricas por execução](analysis/summary.json)

| Caso | Condição | Conceitos completos | Precisão 0–2 | Chunks no prompt | Tokens técnicos / entrada | Primeiro visível / total (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Canais | Sem RAG | 1/3 | 0 | 0 | 0 / 257 | 118 / 1.769 |
| Canais | Adaptativo | 2/3 | 2 | 0 | 0 / 270 | 912 / 2.871 |
| Canais | Manual | 2/3 | 1 | 2 | 526 / 965 | 2.177 / 3.568 |
| Pagamentos | Sem RAG | 1/4 | 1 | 0 | 0 / 263 | 130 / 1.912 |
| Pagamentos | Adaptativo | 1/4 | 1 | 2 | 472 / 917 | 546 / 4.181 |
| Pagamentos | Manual | 1/4 | 1 | 3 | 765 / 1.210 | 2.702 / 6.329 |
| Jank | Sem RAG | 1/3 | 0 | 0 | 0 / 483 | 769 / 3.553 |
| Jank | Adaptativo | 2/3 | 2 | 5 | 1.349 / 2.014 | 671 / 3.782 |
| Jank | Manual | 2/3 | 2 | 2 | 582 / 1.247 | 2.756 / 4.793 |

Os três casos centrais cobriram **5/10 conceitos completos** tanto no adaptativo
quanto no manual e **3/10** sem RAG. Isso não apaga diferenças qualitativas.
O manual mudou o tipo de evidência usada em pagamentos e manteve o jank
com menos contexto, enquanto a descrição de canais ficou tecnicamente pior
que a adaptação vazia. A comparação tem um resultado por condição e pergunta.
Ela não indica que aumentar, reduzir ou trocar o contexto seja sempre benéfico.

Nas **34 respostas** houve quatro aceitas pela rubrica estrita, 17 com precisão
2, 12 com precisão 1 e cinco com precisão 0. A relevância recebeu 2 em 30.
A naturalidade recebeu 2 em todas, o que mostra pouca capacidade discriminante
dessa escala nesta amostra. O grounding foi adequado em dez, parcial em dez,
inaplicável em onze e não sustentado em três. Houve nove flags de erro
prévias e sete observações adicionais, contadas por resposta. Nenhuma saída
real foi detectada como objeto/array JSON de nível superior. As quatro sondagens
SSE fictícias têm sua própria trilha e não entram nessas contagens.
Os aceitos foram Flutter/widgets, desenho offline composto, normalização e
o caso Hybrid de recuperação com fixture confirmado. Os dados misturam
controles, repetições e perguntas de desenvolvimento, portanto o agregado não
mede precisão populacional. [Dados detalhados](analysis/summary.json) · [Sondagens](analysis/evidence.json)

## Proposta para Adaptive RAG V2

1. **Rotular cada estágio.** Use os IDs do Inspector para medir, separadamente, recuperação de pelo menos uma passagem relevante em Top-K, retenção pós-seleção, inclusão pós-orçamento, cobertura dos conceitos e erros materiais. Acompanhe queries com evidência disponível e contexto vazio, separando isso de abstenção adequada. Faça avaliação cega por afirmação onde houver pessoa revisora. Congele dev/holdout antes de experimentar.
2. **Seleção com suporte de passagem e de intenção.** Experimente trocar vetos de título e contagem global por sinais graduais de frase, identificadores, seção e corpo. Para perguntas compostas, compare reservar cobertura por intenção com o comportamento atual. Um resgate de contexto vazio deve exigir evidência de pertinência e respeitar fronteiras de perfil/privacidade. Compare com casos fora de Flutter e com perguntas sem evidência antes de escolher limiares.
3. **Isolar mudanças.** Compare versão atual, melhoria de ranking, seleção V2 e controle manual de forma incremental, com o mesmo corpus e modelo. Só avalie prompt e modelo depois de medir retrieval e contexto. Use latência e tokens por etapa como contrapeso. Reserve o teste final para uma configuração congelada.

| Linha de trabalho | Problema que pode abordar | Evidência para avançar |
| --- | --- | --- |
| Correção da base | Async e lifecycle dos canais pouco explícitos. Lacuna de estados do provedor em pagamentos. | Avaliar precisão dos trechos com fonte oficial e a recuperação de passagens corrigidas. |
| Retrieval | Candidatos periféricos superam HTTP para idempotência. | Testar recuperação por faceta e reranking com relevância anotada, mantendo câmbio de modelos fora desta etapa. |
| Seleção adaptativa | Dois candidatos corretos de canais excluídos e conceito de Future amplo demais. | Demonstrar ganho de retenção e cobertura sem preencher falsos vazios em perguntas comportamentais ou sem apoio. |
| Context Engineering | Contexto de jank inclui integrações adjacentes e há evidência profissional fictícia em perguntas técnicas. | Medir remoção de duplicatas e pertinência marginal. Separar evidência profissional autorizada, admissível e usada. |
| Prompt Engineering | O modelo pode contradizer um exemplo correto e extrapolar experiências. | Fazer A/B com contexto fixo, avaliando compromisso factual e completude sem transformar a resposta em checklist. |
| Validação de formato | Objetos inteiros podem passar quando se espera prosa. | Detectar wrappers no modo Natural, preservar SQL/código legítimo e decidir recuperação com feedback observável. |
| Modelo mais capaz | O controle de canais mostra limite na utilização das evidências. | Comparar depois com pipeline e prompt fixos. A amostra atual não estima ganho de trocar o modelo. |

## Reprodução e testes

Os arquivos desta etapa se restringem ao diretório `evaluation/technical-regression`.
O manifest registra revisão de produção, plano, dataset, rubricas, fixture e
hashes por artefato. Use diretórios de saída novos. As três perguntas reservadas
são excluídas pelo executor. O script de análise pode rodar sem LM Studio
quando se omite `--tokenize-context`. O comando com a opção usa o tokenizador
local e não pede uma nova geração. Para avaliar outra execução, revise suas
respostas e aplique as mesmas rubricas antes de gerar o resumo.

```bash
.venv/bin/python evaluation/technical-regression/run.py /tmp/technical-regression-replay
.venv/bin/python evaluation/technical-regression/analyze.py /tmp/technical-regression-analysis \
  --results evaluation/technical-regression/results \
  --reviews evaluation/technical-regression/reviews.jsonl --tokenize-context

.venv/bin/python -m unittest discover -s tests
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer \
  IC_MACOS_LIVE_VALIDATION=1 IC_TEMPERATURE=0 swift test --package-path macos-app
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer swift test --package-path swift-capture
```

As suítes existentes totalizaram **258 aprovados** (209 Python, 43 Swift App
com opt-in, 6 Swift Capture). O opt-in executou duas solicitações adicionais
com áudio sintético, sendo a primeira cancelada, e não integra a matriz de
avaliação. Assim houve 24 solicitações novas da avaliação e duas do teste,
abaixo do teto de 30. O histórico real, os artefatos anteriores, as regras de
retrieval e os prompts de produção foram preservados.
