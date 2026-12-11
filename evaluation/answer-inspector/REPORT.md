# Answer Inspector & Generation Observability

11 de dezembro de 2026 · macOS 26.7.3 · execução local

## Arquitetura

O Inspector é iniciado por opt-in a cada execução do app. O Python cria um coletor em memória associado à geração e observa os valores produzidos pelo pipeline. O registro usa o plano da pergunta, as tentativas de retrieval, as decisões do Context Builder e o payload já preparado para o LM Studio. Os prompts, a base técnica, os rankings e as regras de seleção continuam os mesmos.

A captura da resposta começa depois da remoção do reasoning privado e antes do parser de citações. Isso permite comparar a saída visível recebida do modelo com a resposta processada. O parser SSE não copia eventos de reasoning, nem o bloco inline filtrado. O app acrescenta ao export o texto que chegou à resposta principal, que pode diferir do texto processado pelo backend quando um cancelamento faz o Swift descartar deltas tardios.

O backend serializa o relatório fora do loop de streaming. Depois do desfecho, envia trechos limitados pelo protocolo JSON Lines. Cada trecho carrega a identidade da geração no envelope. O Swift aceita apenas o relatório da geração exibida e decodifica o documento fora da fila principal. O Inspector fica recolhido junto à resposta e mostra o último diagnóstico disponível. Ativação e exportação têm avisos separados. O SQLite continua salvando somente os campos habituais do histórico. [Protocolo JSON Lines](../../docs/live-json-protocol.md)

## Schema do JSON

O objeto tem `schema_version: 1`. Valores ausentes usam `null` ou ficam fora do objeto quando a execução termina antes de produzir o grupo.

| Grupo | Conteúdo |
| --- | --- |
| Identidade | `session_id`, `question_id`, `generation_id` e `status`. No app, novas tentativas com os mesmos IDs de segmentos da sessão mantêm o ID da pergunta. A execução standalone cria IDs para pergunta e geração e usa sessão nula. |
| `question`, `profile`, `answer_style` | Original, interpretação, normalização anterior ao plano e correções com trecho, intervalo, aplicação e motivo. As intenções têm rótulo, query e conceito quando produzido pelo plano. O campo `classification` vem do detector quando há classificação. `estimated_complexity` fica nulo porque o pipeline não gera essa métrica. |
| `retrieval.queries` | Texto, estratégia efetiva e ranking de cada consulta real. BM25 e semantic mostram os candidatos retornados pela consulta e seus scores originais. Hybrid também mostra o ranking da fusão antes do corte, os scores e as posições das listas de origem quando disponíveis. |
| `retrieval.chunks` | Ordem recuperada após a união das consultas, seleção adaptativa e posição selecionada. Um `label` identifica conteúdo que entrou no prompt. `included_text` é o trecho efetivo, `partial` sinaliza recorte e `context_reason` indica o motivo disponível. IDs em `cited_chunk_ids` vêm do modelo. Scores e citações descrevem ranking e uso, sem medir confiança ou sustentação factual. |
| Contexto profissional e ausência de resultados | `professional_query` e `professional_records_included` mostram a consulta efetiva e os registros confirmados incluídos no prompt quando cada entrada profissional foi autorizada. `empty_reason` distingue RAG desativado, recuperação indisponível, ausência de ranking, seleção vazia e exclusão no contexto. Fallback é indicado sem o corpo de erros do provedor. |
| `prompt` e `model` | System prompt, mensagens, entrada enviada no corpo HTTP, blocos efetivos e renderização do SDK local quando recuperada para as mensagens exatas. Modelo enviado e reportado, backend, endpoint sem credenciais, temperatura, limite de saída e parâmetros de reasoning. Cabeçalhos de autenticação ficam fora do relatório. |
| `output` | `raw_visible_model_text` precede a remoção de citações. `processed_text` é o resultado no backend. A exportação SwiftUI acrescenta `displayed_text`. `transformations` aponta filtragem de thinking inline, remoção de citações ou trim do CLI quando ocorreu. |
| `tokens`, `latency_ms` | Contagem para orçamento com fonte, tokens reportados pelo backend ou indisponíveis e tamanho da janela. Tempos em ms para interpretação, retrieval técnico e profissional, contexto, preparação da requisição, primeiro conteúdo visível, geração restante, processamento final e ponta a ponta. |
| `observer_collection_ms` | Tempo local medido nas rotinas instrumentadas de coleta e preparação do documento. A codificação JSON final, o envio IPC e a apresentação Swift ficam fora desse contador. |

## Uso e reprodução

Carregue o Qwen 9B no LM Studio local. Na raiz do projeto, use a opção de exportação com um caminho novo. O CLI avisa antes de gerar e cria o arquivo com permissões `0600`. `--inspect` exercita a coleta em memória e `--inspect-json` habilita a coleta e solicita a exportação. `--output-json` mantém o relatório resumido existente. A modalidade standalone usa seu próprio prompt e não executa o plano adaptativo da sessão live.

```bash
export IC_LMSTUDIO_MODEL=qwen3.5-9b-mlx IC_LMSTUDIO_BACKEND=native
export IC_TEMPERATURE=0 IC_MAX_TOKENS=384 IC_DISABLE_THINKING=0
.venv/bin/python -m interview_copilot rag answer \
  "How do MethodChannel and EventChannel differ?" --profile mobile \
  --context-window 8192 --inspect-json /tmp/channels-rag.interview-inspection.json
.venv/bin/python -m interview_copilot rag answer \
  "How do MethodChannel and EventChannel differ?" --profile mobile \
  --context-window 8192 --no-rag --inspect-json /tmp/channels-no-rag.interview-inspection.json
.venv/bin/python evaluation/answer-inspector/replay_live.py /tmp/answer-inspector-replay
```

A matriz principal usa o protocolo live de produção com as cinco perguntas solicitadas e uma fonte que emite transcrições fictícias. Usa Mobile, estilo Natural, normalização habilitada, acionamento manual, temperatura 0, limite de 384 tokens e modelo Qwen3.5 9B MLX em janela de 8.192. A opção native usa o template local com thinking desligado e a requisição não envia um override de `reasoning`. O candidato e a vaga são fictícios. Cada condição RAG usa BM25 quando habilitada. Houve dez gerações com Inspector e dez controles correspondentes sem Inspector. A ordem ligado/desligado foi alternada dentro de cada condição. [Script](replay_live.py) · [Dados fictícios do candidato](../../professional/examples/candidate-fictional.toml) · [Vaga fictícia](../stability/job-fictional.md)

## As dez gerações

As contagens de tokens são do backend. A coluna de evidências mostra os totais recuperados, selecionados, incluídos e citados, nessa ordem. O primeiro conteúdo visível é medido depois do filtro de citações.

| Pergunta e condição | Evidências | Tokens entrada / saída | Primeiro conteúdo (ms) | Ponta a ponta (ms) |
| --- | ---: | ---: | ---: | ---: |
| 1. Dart e Flutter, [com RAG](results/q01-rag.json) | 8 / 1 / 1 / 1 | 999 / 92 | 816 | 2.641 |
| 1. Dart e Flutter, [sem RAG](results/q01-no-rag.json) | 0 / 0 / 0 / 0 | 512 / 85 | 671 | 2.347 |
| 2. Idempotência em pagamentos, [com RAG](results/q02-rag.json) | 5 / 2 / 2 / 1 | 917 / 174 | 451 | 3.995 |
| 2. Idempotência em pagamentos, [sem RAG](results/q02-no-rag.json) | 0 / 0 / 0 / 0 | 263 / 89 | 111 | 1.879 |
| 3. Jank no isolate de UI, [com RAG](results/q03-rag.json) | 5 / 5 / 5 / 2 | 2.014 / 148 | 617 | 3.692 |
| 3. Jank no isolate de UI, [sem RAG](results/q03-no-rag.json) | 0 / 0 / 0 / 0 | 483 / 135 | 685 | 3.444 |
| 4. MethodChannel e EventChannel, [com RAG](results/q04-rag.json) | 5 / 0 / 0 / 0 | 270 / 96 | 127 | 2.054 |
| 4. MethodChannel e EventChannel, [sem RAG](results/q04-no-rag.json) | 0 / 0 / 0 / 0 | 257 / 83 | 101 | 1.793 |
| 5. Desacordo sobre uma migração, [com RAG](results/q05-rag.json) | 5 / 0 / 0 / 0 | 276 / 69 | 169 | 1.537 |
| 5. Desacordo sobre uma migração, [sem RAG](results/q05-no-rag.json) | 0 / 0 / 0 / 0 | 263 / 74 | 109 | 1.587 |

### Observações factuais

- **Dart e Flutter.** Três consultas produziram oito candidatos distintos. *Flutter Fundamentals* liderou a consulta primária com BM25 18,79. O trecho introdutório de *Dart Fundamentals*, em segundo com 18,08, foi o único incluído e recebeu o rótulo E1. O modelo citou E1. [Geração 1 com RAG](results/q01-rag.json)
- **Idempotência.** Com RAG, a resposta menciona lock distribuído ou transação atômica para concorrência. Entraram um trecho de padrões de arquitetura, E1, e outro de integração de um plugin Android, E2. O modelo citou E1. O trecho de plugin está no contexto e trata de outra área. [Geração 2 com RAG](results/q02-rag.json)
- **Jank.** A resposta com RAG citou os trechos sobre isolates para CPU e diagnóstico do orçamento de frames. O contexto também incluiu integração iOS e Android sem citação. Sem RAG técnico, o modelo mencionou `runAsync` e apresentou experiência de sincronização como própria. O registro profissional que entrou no prompt era marcado como fictício. [Com RAG](results/q03-rag.json) · [Sem RAG](results/q03-no-rag.json)
- **Canais Flutter.** A variante sem RAG chamou `MethodChannel` de síncrono e descreveu `EventChannel` como um stream bidirecional. Essas afirmações já estão no texto bruto recebido. A API Flutter retorna um `Future` para a chamada de método e documenta o stream de eventos do plugin para os ouvintes em Dart. Com RAG, o ranking recuperou dois trechos sobre canais nas primeiras posições, mas a seleção adaptativa descartou todos os candidatos antes do Context Builder. [Com RAG](results/q04-rag.json) · [Sem RAG](results/q04-no-rag.json) · [Flutter MethodChannel](https://api.flutter.dev/flutter/services/MethodChannel/invokeMethod.html) · [Flutter EventChannel](https://api.flutter.dev/flutter/services/EventChannel/receiveBroadcastStream.html)
- **Desacordo sobre migração.** A variante com RAG recuperou cinco candidatos, incluindo testes de migração de dados offline, e nenhum entrou no contexto. As duas variantes sugeriram uma prova de conceito, com diferença nas ações de alinhamento e decisão relatadas. [Com RAG](results/q05-rag.json) · [Sem RAG](results/q05-no-rag.json)
- **Formatação.** Nenhuma das dez respostas brutas exibiu uma resposta envelopada em JSON. Nas três que incluíram evidência técnica, a saída bruta tinha a linha de citações e a resposta processada a omitiu. Um teste SSE fictício injeta JSON como conteúdo do modelo para conferir que aparece dos dois lados, com a remoção separada das citações. [Teste](../../tests/test_answer_inspector.py)

### Hipóteses para investigar em outra etapa

- Em canais, os dois primeiros resultados já tinham conteúdo pertinente e a perda apareceu na seleção. O diagnóstico delimita a investigação às regras de correspondência e seleção, sem atribuir causalidade a uma regra específica.
- Em pagamentos e jank, há trechos incluídos que parecem periféricos. A amostra mostra a inclusão, mas não permite concluir que esses trechos induziram um erro ou influenciaram a resposta.
- Em jank sem RAG, o prompt ainda tinha contexto profissional fictício. A captura confirma que o modelo produziu a alegação pessoal apesar da indicação de ficção. Uma comparação futura com o mesmo prompt, removendo apenas esse contexto, poderia testar sua influência.

## Overhead e limites das medições

Nos dez pares, a diferença mediana ligado menos desligado foi **+9,26 ms** ponta a ponta e **−0,94 ms** até o primeiro conteúdo visível. As faixas foram **−227,33 a +121,09 ms** e **−19,56 a +111,78 ms**, respectivamente. A coleta local instrumentada teve mediana de **0,24 ms**, com faixa de **0,15 a 0,71 ms**. Entre o fim da geração e o último fragmento do diagnóstico, o cliente do replay observou mediana de **1,55 ms**, com faixa de **0,99 a 2,91 ms**. Essa última medida inclui o transporte do protocolo e precede o decode e a renderização no SwiftUI. [Pares e métricas](results/overhead.json)

A variação da inferência e os estados de cache do servidor afetam as diferenças entre pares. O teste tem uma observação por configuração em cada pergunta e alterna a ordem, sem controlar o cache do LM Studio. Os deltas ponta a ponta descrevem a amostra, sem isolar o custo de CPU do Inspector.

A preparação da requisição mede construção do corpo e resolução da rota, antes da serialização HTTP. A geração restante vai do primeiro conteúdo visível ao encerramento SSE, quando ambos existem. Ela pode incluir latência de transporte e trabalho do provedor. O TTFT reportado pelo servidor fica separado do primeiro conteúdo visível do cliente. Prefill e decoding ficam indisponíveis porque o backend usado não forneceu durações independentes com o alcance necessário. A reprodução também exclui tempo de áudio e de inicialização da sessão. [Eventos SSE do LM Studio](https://lmstudio.ai/docs/developer/rest/streaming-events) · [Estatísticas da API nativa](https://lmstudio.ai/docs/developer/rest/chat)

A renderização do SDK reaproveita o template aplicado pelo tokenizador às mensagens efetivas. Ela é uma observação local, distinta do prompt interno do servidor. Nesta matriz, a contagem local coincidiu com os tokens de entrada reportados em todos os casos. Quando a renderização ou o uso do backend faltam, o relatório marca a indisponibilidade e identifica a estimativa usada para orçamento. [SDK do LM Studio](https://lmstudio.ai/docs/python/llm-prediction/working-with-chats)

O diagnóstico opt-in pode conter texto privado que o usuário forneceu ao app. Ele documenta a saída visível e preserva a redação da resposta com as transformações indicadas. As chaves configuradas são redigidas, o histórico SQLite fica fora do fluxo de diagnóstico e o export escolhido pelo usuário pode ser copiado depois da gravação.

## Arquivos alterados

- Python. `rag/inspection.py` concentra schema, correlação dos dados, sanitização e exportação. `rag/{answer,live_answer,cli,hybrid,token_count}.py`, `llm/{client,streaming}.py`, `live.py` e `live_protocol.py` conectam as observações aos pontos existentes.
- Swift. `AnswerInspection.swift`, `BackendProtocol.swift`, `SessionConfiguration.swift`, `SessionViewModel.swift`, `BackendLaunch.swift`, `SettingsStore.swift` e `HistoryExport.swift` tratam recepção, consentimento em memória e exportação. `AnswerInspectorView.swift` e `PracticeView.swift` apresentam a seção recolhível.
- Validação. `tests/test_answer_inspector.py`, `BackendDiagnosticsTests.swift`, `SessionTests.swift` e `LiveAudioTests.swift` cobrem preservação do prompt/ranking, privacidade, snapshots por geração e execução real. `replay_live.py` e `results/` reproduzem e preservam a matriz com dados fictícios.
- Documentação. `docs/live-json-protocol.md`, `macos-app/README.md`, `.gitignore` e este relatório.

## Testes

| Suíte | Aprovados |
| --- | ---: |
| Python | 209 |
| Swift App | 43 |
| Swift Capture | 6 |
| **Total** | **258** |

```bash
.venv/bin/python -m unittest discover -s tests
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer \
  IC_MACOS_LIVE_VALIDATION=1 IC_TEMPERATURE=0 swift test --package-path macos-app
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer swift test --package-path swift-capture
```

O teste opt-in Swift usou áudio sintetizado, o backend local real e um banco temporário. Ele cancelou a geração automática, concluiu a geração manual e conferiu que o Inspector recebido continha a resposta exibida. Os controles da janela SwiftUI foram compilados. O fluxo de clique da janela não foi automatizado nesta etapa.
