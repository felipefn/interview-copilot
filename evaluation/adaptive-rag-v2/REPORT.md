# Adaptive RAG V2

O V2 passa a incluir os dois trechos pertinentes sobre `MethodChannel` e `EventChannel`. Também seleciona semântica HTTP para retries de pagamentos e reduz de cinco para dois os trechos sobre jank. O Qwen ainda descreveu a resposta de `MethodChannel` como síncrona. A seleção melhorou nos perfis AI e Hybrid no conjunto de desenvolvimento. Em Mobile, melhorou nos casos centrais, mas duas perguntas do golden ficaram vazias após a mudança.

## O que mudou

A seleção V1 exigia que pelo menos uma âncora do pedido aparecesse no título ou na seção. O BM25 já entregava os dois trechos de canais em primeiro e segundo lugar. A comparação trazia os dois identificadores no corpo sob o título *Choosing a Flutter-to-host transport*. O exemplo trazia só `MethodChannel` como âncora literal. O primeiro perdeu pelo veto do título e o segundo pelo requisito de outra âncora. Em pagamentos, a passagem de HTTP chegou em quinto e perdeu pelo título. Dois trechos periféricos passaram por termos como *design*, *API* e *request*. No jank, cinco passagens passaram por termos de plataforma ou integrações adjacentes. [Regressão anterior](../technical-regression/REPORT.md) · [Gates reproduzidos](../technical-regression/analysis/evidence.json)

- A decisão de buscar usa o teor da pergunta e do antecedente quando há uma continuação. Saberes fundamentais podem acionar busca. Um pedido puramente experiencial pula a busca técnica, e uma pergunta técnica sem suporte pode terminar com contexto vazio. O fluxo profissional continua independente da busca técnica e da opção de a desabilitar. A desambiguação do verbo inglês *resume* é aplicada só ao plano de busca.
- Na seleção, uma correspondência literal no corpo admite evidência com título genérico. Termos específicos, termos no título, posição e concordância entre rankings ajudam a decidir quando o corpo sustenta a passagem. Em Hybrid, concordância entre os braços e posição semântica reforçam um candidato. Em Semantic, esse reforço exige posições altas repetidas em consultas da mesma pergunta. As pontuações BM25, cosseno e RRF conservam suas próprias escalas.
- A seleção prioriza intenções ainda sem suporte, identificadores inéditos e cobertura complementar. Um exemplo com o identificador pode entrar ao lado da comparação. Uma passagem focada de rank alto pode complementar uma intenção usando o mesmo vocabulário quando acrescenta outra seção ou outro documento com título pertinente. O Context Builder elimina sobreposição entre recortes da mesma seção e evita separar um parágrafo da condição imediatamente seguinte quando o marcador textual é reconhecido. Mantém cinco vagas, 1.500 tokens técnicos e 600 profissionais no live, além da reserva de saída e do limite da janela.
- O Answer Inspector registra estratégia, consultas e candidatos, recuperação tentada ou dispensada, uso efetivo, motivos de seleção e de exclusão do contexto, e tokens separados. A cobertura mostra as intenções para as quais o trecho efetivamente incluído ainda contém termos de suporte. É uma medida lexical de suporte, sem atribuição de conhecimento ao modelo. A inspeção continua opt-in, com os mesmos controles de redação de segredos e exportação privada. Os replays usam enunciados de avaliação, corpus público do projeto e fixtures profissionais fictícios. [Seleção](../../src/interview_copilot/rag/adaptive_selection.py) · [Empacotamento](../../src/interview_copilot/rag/context.py) · [Inspeção](../../src/interview_copilot/rag/inspection.py)

## Seleção antes da geração

O replay executou a preparação live em V1 e V2 com o mesmo corpus e o mesmo `top_k`. Foram **49 perguntas distintas** em BM25, incluindo 30 do golden de desenvolvimento e 19 da regressão técnica. Um segundo passe repetiu as 11 perguntas Hybrid com a estratégia padrão Hybrid e embeddings locais Nomic, usando SQLite temporário. A pergunta de formato duplicada e os splits reservados ou finais ficaram fora. Nenhuma geração de texto foi executada durante os replays. [Executor](evaluate_selection.py) · [Replay BM25](selection-bm25.json) · [Replay Hybrid](selection-hybrid.json)

Cada denominador da tabela usa os rótulos positivos do golden original. Um acerto requer que a seção chegue ao contexto efetivo. A coluna de avaliações com acerto tem denominador de nove perguntas respondíveis por perfil. Uma seção fora da lista positiva fica sem julgamento, pois a anotação original é parcial. Os três controles BM25 e o controle repetido com Hybrid ficaram vazios nas duas versões.

| Golden dev, por perfil e estratégia | Seções esperadas V1 → V2 | Perguntas com acerto V1 → V2 | Passagens incluídas V1 → V2 | Contextos vazios V1 → V2 |
| --- | ---: | ---: | ---: | ---: |
| Mobile · BM25 | 12/19 → 11/19 | 7/9 → 6/9 | 28 → 17 | 2 → 4 |
| AI · BM25 | 9/19 → 11/19 | 7/9 → 7/9 | 18 → 22 | 3 → 1 |
| Hybrid · BM25 | 9/31 → 10/31 | 7/9 → 8/9 | 30 → 31 | 2 → 1 |
| Hybrid · BM25 + Nomic | 8/31 → 12/31 | 7/9 → 9/9 | 30 → 30 | 2 → 1 |

A revisão dirigida abaixo usa o corpo dos trechos e as rubricas originais. Os nomes são seções do corpus. No painel central de canais, pagamentos, jank e sincronização composta, houve **4 → 7 passagens diretamente úteis** e **6 → 0 periféricas** entre os trechos incluídos. A contagem se aplica a esses quatro casos revisados.

| Caso | V1 | V2 | Cobertura no contexto |
| --- | --- | --- | --- |
| Canais | Vazio | *Choosing a Flutter-to-host transport* e *MethodChannel request example* | Recupera contraste entre uma resposta e um stream, mais o exemplo com `Future`. |
| Pagamentos | Padrões e ownership de plugin Android | *HTTP resource semantics* | Recupera idempotência HTTP. Isolamento SQL, outbox e reconciliação externa seguem ausentes do contexto. |
| Jank | Os dois trechos diretos e três periféricos de Swift, Futures e ownership de plugin Android | *Frame budgets and diagnosis* e *Isolates for CPU-bound work* | Mantém diagnóstico por trilha e trabalho de CPU em worker. |
| Sincronização composta | Dois trechos específicos e um de testes genéricos de Flutter | *Local reads and durable writes* e *Testing restart, reconnect, and migration* | Mantém escrita durável e replay, além da validação após reinício, em ambas as versões. |
| Flutter e Dart fundamentais | Um trecho introdutório por pergunta | Os mesmos trechos de *Flutter Fundamentals* e *Dart Fundamentals* | A busca técnica segue útil em ambas as definições. |
| AI · paráfrases no split | *Separating ingestion and serving* e *Integrity and evaluation tests* | *Retrieval validation*, *Generalization and leakage* e *Metrics, operating points, and reproducibility* | Recupera evidência sobre vazamento e grupos de paráfrases. A orientação sobre métricas de classificação fica periférica à estimativa de incerteza pedida. |
| Hybrid · filas e recuperação | No BM25, *Load, migration, and recovery tests* e *Testing restart, reconnect, and migration* | Mesmos trechos em BM25. No Hybrid padrão, retém esses dois e descarta dois outros sobre sincronização | Preserva a faceta de recuperação. O registro profissional fictício verificado é fornecido separadamente nas gerações. |
| Conflito de migração | Vazio | Vazio | A busca foi tentada. Nenhum trecho forneceu evidência técnica pertinente. |

No Hybrid, a pergunta composta sobre `Isolate.run` e `asyncio` preservou *Isolates for CPU-bound work* e *Choosing an execution model* nos dois modos. No caso de animação com sensor, o V2 perdeu *Choosing a Flutter-to-host transport*. Na pergunta que combina retomada de WebSocket com latência de geração, o trecho de reconexão permaneceu, e nenhum dos dois braços entregou a passagem esperada de prefill. As perdas Mobile do golden abrangem cena de iPad, memória e uma das seções de injeção de dependência. O caso de deep link já estava vazio em V1. [Rubricas técnicas](../technical-regression/dataset.jsonl) · [Goldens](../retrieval_golden.jsonl)

### Tokens e latência da preparação

Contagem estimada do bloco técnico no replay, incluindo os vazios. Cada tempo é a mediana, entre perguntas, da mediana das repetições aquecidas de cada pergunta. Foram nove repetições BM25 e sete Hybrid, com alternância V1/V2 e Inspector ativo. O tempo de busca Hybrid inclui o cálculo do embedding por consulta, sem a construção inicial do índice.

| Perfil e estratégia | Perguntas | Tokens técnicos totais V1 → V2 | Mediana de tokens V1 → V2 | Busca, ms V1 → V2 | Seleção, ms V1 → V2 | Empacotamento, ms V1 → V2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mobile · BM25 | 27 | 21.366 → 13.429 | 965 → 544 | 0,07 → 0,08 | 0,36 → 1,37 | 0,66 → 0,32 |
| AI · BM25 | 11 | 5.807 → 7.050 | 557 → 783 | 0,12 → 0,12 | 0,38 → 1,49 | 0,33 → 0,54 |
| Hybrid · BM25 | 11 | 8.940 → 9.466 | 788 → 787 | 0,08 → 0,09 | 0,14 → 1,10 | 0,54 → 0,53 |
| Hybrid · BM25 + Nomic | 11 | 9.491 → 9.182 | 1.100 → 964 | 11,60 → 11,56 | 0,43 → 2,10 | 1,04 → 0,99 |

Os máximos V2 foram de 1.403 tokens em BM25 e 1.349 no Hybrid padrão. A seleção acrescentou cerca de 1–2 ms de trabalho mediano por pergunta. No BM25, o contexto total estimado caiu de 36.113 para 29.945 tokens. O aumento em AI decorreu em parte de evidências incluídas em perguntas que antes ficavam vazias. Alguns desses novos trechos ainda são periféricos. [Replay BM25](selection-bm25.json) · [Replay Hybrid](selection-hybrid.json)

## Geração com Qwen 9B

Foram feitas **oito gerações novas** após a seleção, comparadas com **oito respostas V1 já arquivadas**. As condições usaram `qwen3.5-9b-mlx`, API local Native, temperatura 0, Natural, 384 tokens de saída, janela de 8.192, reasoning do backend e BM25 para equivalência exata com as respostas anteriores. O executor verificou modelo, configuração, pergunta, perfil, estilo, igualdade dos registros profissionais e hash dos controles. O Hybrid padrão foi avaliado apenas na seleção. [Executor](generate.py) · [Matriz e hashes](results/manifest.json) · [Tokens históricos](../technical-regression/analysis/context-tokens.json)

| Caso | Tokens técnicos V1 → V2 | Entrada do backend V1 → V2 | Conceitos da rubrica V1 → V2 | Observação da revisão |
| --- | ---: | ---: | ---: | --- |
| Canais | 0 → 526 | 270 → 965 | 2/3 → 2/3 | Ainda diz *one synchronous reply*. O exemplo com `Future` estava presente. A descrição de stream e a escolha entre os canais estão corretas. [V2](results/tr-channels.json) |
| Pagamentos | 472 → 269 | 917 → 714 | 1/4 → 1/4 | Usa chave estável, porém sugere `PATCH` como base de idempotência sem definir contrato durável, race ou conflito de payload. O cenário de efeito externo ambíguo e a reconciliação continuam ausentes. [V2](results/tr-payments.json) |
| Jank | 1.349 → 582 | 2.014 → 1.247 | 2/3 → 2/3 | Distingue as trilhas e identifica custo de rebuild/layout. Omite a medição posterior à intervenção e deixa de sugerir offload explícito. [V2](results/tr-ui-jank.json) |
| Flutter | 284 → 284 | 977 → 977 | 3/3 → 3/3 | Descreve composição e renderização com integração nativa quando necessária. [V2](results/tr-widgets.json) |
| Dart | 305 → 305 | 999 → 999 | 1/3 → 1/3 | Repete o alvo genérico de bytecode embarcado, omite JIT em debug e AOT em release e não delimita a alegação de linguagem única. [V2](results/tr-dart-build.json) |
| Sem evidência técnica | 0 → 0 | 276 → 276 | 1/3 → 1/3 | Propõe prova de conceito e métricas. Falta ouvir as posições e explicitar a comunicação da decisão. [V2](results/tr-migration.json) |
| AI · split por origem | 567 → 859 | 1.051 → 1.343 | 0/3 → 1/3 | Reconhece a divisão por grupo. Métricas de classificação e coortes substituem indevidamente o procedimento para estimar incerteza da comparação. Omite o teste intocado. [V2](results/dev-ai-paraphrase-split.json) |
| Hybrid · teste de recuperação | 531 → 531 | 1.296 → 1.296 | 3/3 → 3/3 | Mantém fila durável, reinício e replay observado. A conclusão de ausência de perda deve ser lida como observação do cenário do fixture. [V2](results/dev-hybrid-verified-disconnect.json) |

Os conceitos do V1 vêm das notas históricas. A revisão do V2 usa a mesma rubrica e conhece a condição. `invokeMethod` retorna `Future` e `EventChannel` entrega eventos por stream. A propriedade de idempotência em `PATCH` depende de como a operação é construída. A recomendação de inspecionar jank em modo profile é consistente com a documentação do Flutter. [invokeMethod](https://api.flutter.dev/flutter/services/MethodChannel/invokeMethod.html) · [EventChannel](https://api.flutter.dev/flutter/services/EventChannel-class.html) · [RFC 5789](https://www.rfc-editor.org/rfc/rfc5789.html#section-2) · [Modos do Flutter](https://docs.flutter.dev/testing/build-modes) · [Notas históricas](../technical-regression/reviews.jsonl)

A soma dos tokens de entrada reportados pelo backend foi 7.800 → 7.817. As medianas de primeiro texto e de ponta a ponta foram 864 → 2.237 ms e 3.890 → 4.017 ms. São medições entre rodadas históricas, com variação do backend, aquecimento e reutilização interna de prefixos fora do controle experimental. Casos com o mesmo total de tokens variaram em ambos os sentidos. A medição pareada do replay é a medida de custo da mudança de seleção. [Artefatos pareados](results/manifest.json)

## Validação, limitações e próximos experimentos

- Python, **218 aprovados**, incluindo **9 novos**. Os casos cobrem reconhecimento literal e qualificado, exemplos complementares, duplicatas, rank semântico independente de escala, evidência inexistente, seleção composta, fundamentos, proteção de condicionais, separação profissional e observabilidade nos três estilos.
- Swift App, **43 aprovados**, sendo 42 na suíte padrão e o teste opt-in de integração executado separadamente. A integração usou áudio sintetizado, histórico temporário e duas solicitações locais ao Qwen, uma cancelada e outra concluída. A resposta concluída teve cinco fontes, primeiro texto em 601 ms e ponta a ponta em 2.454 ms. O total foi de dez solicitações ao Qwen nesta etapa, contando a avaliação e a integração.
- Swift Capture, **6 aprovados**. Total de **267 testes aprovados**.
- A amostra de desenvolvimento é pequena, com anotação incompleta e exposta ao ajuste. A próxima medição precisa usar as três perguntas reservadas depois de congelar a política. Também é preciso anotar mais trechos periféricos, sobretudo em AI, e testar a preservação de cobertura nas perguntas Mobile de cena, retenção de memória e animação.
- A seleção atual só trabalha com o que aparece no pool. Uma próxima avaliação pode testar recuperação explícita por faceta para idempotência de efeito externo e para perguntas com conceitos distribuídos. Testes de geração separados devem medir fidelidade a `Future`, distinção debug/release e reconciliação, isolando contexto de capacidade do modelo.
- Os sinais de correspondência são principalmente em inglês e não reconhecem toda paráfrase em português ou em outros idiomas. As condições de contexto dependem de marcadores textuais e da estrutura Markdown. O perfil Hybrid foi medido com embeddings locais, e Semantic isolado foi coberto por teste determinístico.

Arquivos de produção alterados em [planejamento](../../src/interview_copilot/adaptive_question.py), [política](../../src/interview_copilot/rag/adaptive_selection.py), [preparação live](../../src/interview_copilot/rag/live_answer.py), [montagem de evidências](../../src/interview_copilot/rag/answer.py), [Context Builder](../../src/interview_copilot/rag/context.py) e [Answer Inspector](../../src/interview_copilot/rag/inspection.py). A regressão foi adicionada em [test_adaptive_selection.py](../../tests/test_adaptive_selection.py). Os [artefatos da avaliação](.) registram replays e gerações. As três perguntas reservadas continuam sem execução.
