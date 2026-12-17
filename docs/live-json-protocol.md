# Protocolo Live JSON Lines v1

Execute `uv run interview-copilot live --json` a partir da raiz do projeto. As
opções de perfil, idioma, estratégia, contexto profissional e detecção
automática são as mesmas do CLI tradicional. Cada processo executa uma sessão.
O backend aguarda `session.start` antes de preparar o pipeline e abrir a captura.

## Transporte e comandos

Envie um objeto JSON UTF-8 por linha em stdin. Cada linha deve terminar em
`\n` e ter até 16.384 bytes antes do terminador. Use exatamente os campos
`version` (o inteiro `1`), `type` e `request_id`, mais `regeneration` apenas em `answer.regenerate`. Escolha um identificador
diferente para cada comando, com 1 a 64 caracteres ASCII entre letras,
dígitos, ponto, hífen e sublinhado. Leia stdout e stderr continuamente e em
canais separados. Cada evento é enviado com flush imediato.

| Comando | Quando enviar | Confirmação |
| --- | --- | --- |
| `session.start` | Depois de `session.ready`, uma vez por processo | `session.starting`, seguido de `session.started` após a preparação |
| `answer.request` | Com a sessão iniciada, fala recente e nenhuma geração ativa | `answer.started` com um novo `generation_id` |
| `answer.regenerate` | Com a sessão iniciada, uma versão de referência dessa sessão e nenhuma geração ativa | `answer.started` com um novo `generation_id` e o mesmo `question_id` |
| `answer.cancel` | Com uma geração ativa | `answer.cancelled` após fechar o stream. A captura continua |
| `session.stop` | A partir de `session.ready`, inclusive durante a preparação | `session.stopped` após liberar a geração, a captura e os recursos da sessão |

O comando de regeneração usa o ID da versão de referência e a fonte de texto.
Os valores de `source` são `original`, `interpreted` e `corrected`. Para
`interpreted`, a versão de referência precisa ter recebido uma interpretação
automática. Envie `correction` apenas para `corrected`. A correção deve conter
texto e ocupar até 2.048 bytes UTF-8. O backend usa o texto escolhido como a
pergunta do pipeline e rejeita gerações concorrentes com `answer_in_progress`.
Uma repetição do mesmo `request_id` já aceito é ignorada na sessão.

```jsonl
{"version":1,"type":"answer.regenerate","request_id":"retry-1","regeneration":{"generation_id":"g1","source":"corrected","correction":"What is a covering index?"}}
```

O `answer.started` da nova versão preserva a transcrição em `original` e
inclui `provenance` com `source_generation_id`, `source` e `input_text`.
O campo opcional `configuration` registra `profile`, `model`, `style`,
`english_level`, `technical_depth` e `interview_type` quando disponível.
Gerações OpenAI incluem `provider: "openai"` na configuração.
`question.normalized` continua
indicando o texto efetivamente preparado para a geração. Um ID ausente da
sessão retorna `unknown_generation`. Uma fonte de texto indisponível
retorna `question_unavailable`.

`session.started` indica que o pipeline está pronto para iniciar a captura.
A disponibilidade de fala é indicada pelos eventos de transcrição. A preparação
local já iniciada pode terminar antes que os recursos sejam liberados. EOF e
Ctrl+C também encerram a sessão. O processo retorna 0 em um encerramento
normal e 1 em uma falha de execução da sessão. Erros de argumentos do próprio
CLI seguem a convenção do argparse.

Versão incompatível, JSON inválido, campos desconhecidos e comandos fora de
estado retornam `error` sem fechar a sessão. Os códigos incluem
`invalid_json`, `invalid_command`, `unsupported_version`, `unknown_command`,
`line_too_long`, `invalid_state`, `no_transcript`, `answer_in_progress` e
`no_active_answer`. No OpenAI, repetições de um `request_id` de geração já aceito são ignoradas.
Uma falha de geração tem `generation_id` e `fatal: false`.
Os códigos incluem `lm_server_unavailable`, `lm_model_unavailable`,
`lm_connection_timeout`, `lm_response_timeout`, `lm_stream_interrupted`,
`lm_invalid_response`, `lm_http_error`, `lm_authentication_failed`,
`lm_server_busy`, `lm_server_error` e `answer_failed`. A captura continua e
outro `answer.request` pode ser enviado depois da falha. Corpo HTTP, dados SSE
de erro e mensagens de exceção ficam fora do erro estruturado.
Falhas OpenAI usam códigos próprios, como `openai_authentication_failed`,
`openai_model_unavailable`, `openai_stream_interrupted`, `openai_output_limit` e
`openai_call_limit`. Falhas fatais da sessão usam `fatal: true` e são seguidas de encerramento.

O CLI aceita `--interview-type mixed|hr|technical|hiring-manager`. O padrão
é Mixed. O tipo é independente de `--profile` e é fixado ao abrir o
pipeline da sessão. Produtores v1 anteriores podem omitir o campo. A vaga
é carregada na inicialização com o perfil profissional e usada somente no
ranking de registros pertinentes. Seu conteúdo e seus rótulos ficam fora
dos eventos e dos metadados de geração.

## Fonte de áudio

`live --audio-source <id>` fixa a fonte até o encerramento. Os IDs são
listados por `swift-capture list-audio-sources --json`. O padrão explícito
é `system`. A disponibilidade de uma fonte selecionada é validada após
`session.start` e antes de preparar o modelo. A abertura do tap ainda pode
falhar ou pedir acesso de gravação depois de `session.started`.

Falhas de descoberta, indisponibilidade, desconexão, permissão explícita e
captura são fatais e podem usar, respectivamente, `audio_source_discovery_failed`,
`audio_source_unavailable`, `audio_source_disconnected`, `audio_permission_denied`
e `audio_capture_failed`. A fonte escolhida é mantida até o encerramento.

## Eventos

Todo evento tem `version`, `type`, `session_id`, `seq` e `payload`. A sequência
começa em 1 e cresce de um em um em stdout, inclusive quando a transcrição se
intercala com uma resposta. `request_id`, `generation_id` e `segment_id` aparecem
no envelope quando aplicáveis. `session.stopped` é o último evento da sessão.

| Evento | Campos de `payload` |
| --- | --- |
| `session.ready`, `session.starting` | Objeto vazio |
| `session.started` | `profile`, `model`, estratégia configurada (`strategy`), `auto_question` e os campos opcionais `interview_type` e `audio_source` com `id`, `name` e `bundle_id` |
| `transcription.partial`, `transcription.final` | `text`, `timestamp_ms` e `final`. O timestamp é o início do segmento no áudio |
| `question.detected` | Pergunta original (`text`), `kind`, `reason`, `segment_ids`, `deferred` e os campos opcionais `question_id`, `timestamp_ms` e `replaces_segment_ids` |
| `question.normalized` | `text` com a pergunta efetivamente utilizada e `intents` opcional com os rótulos do plano da pergunta |
| `answer.started` | `origin` (`manual` ou `automatic`), `segment_ids` e, quando disponíveis, `question_id`, `original` e `timestamp_ms` da pergunta |
| `retrieval.completed` | Estratégia efetiva (`strategy`), `fallback`, `chunks_retrieved`, `chunks_used`, `professional_records_retrieved`, `professional_records_used` e `sources` quando disponível |
| `answer.delta` | `text` incremental. Concatene os deltas da mesma geração na ordem recebida, preservando espaços e quebras de linha |
| `answer.metrics` | `technical_retrieval_ms`, `professional_retrieval_ms`, `context_ms`, `first_visible_ms`, `generation_ms`, `end_to_end_ms`, `question_understanding_ms` e `cited_source_ids` quando disponível. Medidas indisponíveis são `null` |
| `answer.completed` | Objeto vazio |
| `answer.cancelled` | `reason` (`requested` ou `session_stopped`) e o `cancel_request_id`, quando houver |
| `error` | `code`, `message` e `fatal` |
| `session.stopped` | `reason` (`requested`, `eof`, `interrupted`, `source_ended` ou `error`) |

Substitua cada parcial pela próxima revisão com o mesmo `segment_id`, até o
evento final. Para uma pergunta com vários segmentos, o envelope usa o primeiro
ID em `question.detected` e `segment_ids` contém a ordem original. O
`question_id` identifica a pergunta na sessão com base no primeiro segmento
e permanece estável em revisões e gerações relacionadas. `generation_id`
identifica cada tentativa. `answer.started` pode criar a pergunta diretamente
em pedidos manuais e fornece a redação original do snapshot. `timestamp_ms`
é relativo ao início da captura. Clientes v1 também podem receber eventos sem
os novos campos. A normalização é associada à geração e usa o mesmo ID de
segmento de `answer.started`.

Uma geração tem um `answer.started` e um único desfecho, que pode ser
`answer.completed`, `answer.cancelled` ou um `error` com `generation_id`.
Uma geração manual mantém o `request_id` do pedido original em todos os seus
eventos. Uma geração automática não tem `request_id`. O comando de cancelamento
é correlacionado pelo campo `payload.cancel_request_id`. Durante uma geração,
`question.detected` com `deferred: true` indica uma pergunta pendente. Ela
inicia uma nova geração quando a geração anterior encerra, inclusive após
cancelamento. Se outra pergunta substituir a pendente antes desse momento,
`replaces_segment_ids` identifica os segmentos da pergunta substituída.

O `answer.metrics` de uma tentativa OpenAI pode incluir o objeto opcional
`cloud`, inclusive antes de um desfecho incompleto ou cancelado. Seus campos
são `input_tokens`, `output_tokens`, `reasoning_tokens`, `estimated_cost_usd`,
`session_estimated_cost_usd`, `calls`, `call_limit` e `priced_calls`. O
acumulado da sessão soma os valores disponíveis para `priced_calls` das
`calls` tentadas. Valores de custo são estimativas em USD. Campos indisponíveis
são `null`.

O stdout transporta a fala e a sugestão de que a interface precisa. Retrieval
profissional transmite apenas contagens. O campo opcional `sources` contém
`chunk_id`, `title`, `section`, `category` e `used` para cada resultado técnico.
`used` indica inclusão no prompt. `cited_source_ids` contém os IDs que o
modelo citou. A citação não confirma que a fonte sustente a afirmação.
O protocolo padrão omite o prompt completo, os trechos recuperados e o texto
profissional. Diagnósticos operacionais vão para stderr. Erros estruturados
omitem a mensagem bruta da exceção e o comando bruto recebido.

### Answer Inspector

Em um cliente que suporte o Inspector, inicie `live --json --inspect-answers`
somente após consentimento explícito. Essa opção privada habilita
`answer.inspection`, um evento opcional enviado após o desfecho da geração,
com o mesmo `session_id` e `generation_id`. O payload traz `index` iniciado
em zero, `final`, `text` e `unavailable`. Concatene `text` dos fragmentos
em ordem por geração até `final: true` e então leia o JSON do Inspector.
Os fragmentos podem intercalar com eventos de outras gerações. Descarte
transferências incompletas no encerramento. Um documento acima de 1 MiB
ou impossível de serializar retorna `unavailable: true` com texto vazio.

O evento pode conter perguntas, trechos de conversa, evidências autorizadas,
prompts e respostas. Chaves configuradas, cabeçalhos e conteúdo privado de
reasoning ficam fora dos diagnósticos. O app mantém o diagnóstico de cada
geração em memória durante a consulta da sessão e exporta apenas por ação
explícita. [Schema e avaliação](../evaluation/answer-inspector/REPORT.md)

## Exemplo completo

Esta sessão usa `--auto-question`. Envie `start-1` depois de `session.ready`.
O áudio gera `g1`. Envie `cancel-1` depois de um delta, `answer-2` depois da
confirmação do cancelamento e `stop-1` depois da conclusão de `g2`.

**Stdin**

```jsonl
{"version":1,"type":"session.start","request_id":"start-1"}
{"version":1,"type":"answer.cancel","request_id":"cancel-1"}
{"version":1,"type":"answer.request","request_id":"answer-2"}
{"version":1,"type":"session.stop","request_id":"stop-1"}
```

**Stdout**

```jsonl
{"version":1,"type":"session.ready","session_id":"ecff10427fb34302a879842938ef7886","seq":1,"payload":{}}
{"version":1,"type":"session.starting","session_id":"ecff10427fb34302a879842938ef7886","seq":2,"request_id":"start-1","payload":{}}
{"version":1,"type":"session.started","session_id":"ecff10427fb34302a879842938ef7886","seq":3,"request_id":"start-1","payload":{"profile":"mobile","model":"qwen3.5-9b-mlx","strategy":"bm25","auto_question":true}}
{"version":1,"type":"transcription.partial","session_id":"ecff10427fb34302a879842938ef7886","seq":4,"segment_id":"1","payload":{"text":"How does git re bass","timestamp_ms":1320,"final":false}}
{"version":1,"type":"transcription.final","session_id":"ecff10427fb34302a879842938ef7886","seq":5,"segment_id":"1","payload":{"text":"How does git re bass affect commits?","timestamp_ms":1320,"final":true}}
{"version":1,"type":"question.detected","session_id":"ecff10427fb34302a879842938ef7886","seq":6,"segment_id":"1","payload":{"text":"How does git re bass affect commits?","kind":"direct question","reason":"complete wording and final question mark","segment_ids":["1"],"deferred":false}}
{"version":1,"type":"answer.started","session_id":"ecff10427fb34302a879842938ef7886","seq":7,"generation_id":"g1","segment_id":"1","payload":{"origin":"automatic","segment_ids":["1"]}}
{"version":1,"type":"question.normalized","session_id":"ecff10427fb34302a879842938ef7886","seq":8,"generation_id":"g1","segment_id":"1","payload":{"text":"How does Git rebase affect commits?"}}
{"version":1,"type":"retrieval.completed","session_id":"ecff10427fb34302a879842938ef7886","seq":9,"generation_id":"g1","payload":{"strategy":"bm25","fallback":false,"chunks_retrieved":5,"chunks_used":4,"professional_records_retrieved":0,"professional_records_used":0}}
{"version":1,"type":"answer.delta","session_id":"ecff10427fb34302a879842938ef7886","seq":10,"generation_id":"g1","payload":{"text":"Rebase replays commits"}}
{"version":1,"type":"answer.cancelled","session_id":"ecff10427fb34302a879842938ef7886","seq":11,"generation_id":"g1","payload":{"reason":"requested","cancel_request_id":"cancel-1"}}
{"version":1,"type":"answer.started","session_id":"ecff10427fb34302a879842938ef7886","seq":12,"request_id":"answer-2","generation_id":"g2","segment_id":"1","payload":{"origin":"manual","segment_ids":["1"]}}
{"version":1,"type":"question.normalized","session_id":"ecff10427fb34302a879842938ef7886","seq":13,"request_id":"answer-2","generation_id":"g2","segment_id":"1","payload":{"text":"How does Git rebase affect commits?"}}
{"version":1,"type":"retrieval.completed","session_id":"ecff10427fb34302a879842938ef7886","seq":14,"request_id":"answer-2","generation_id":"g2","payload":{"strategy":"bm25","fallback":false,"chunks_retrieved":5,"chunks_used":4,"professional_records_retrieved":0,"professional_records_used":0}}
{"version":1,"type":"answer.delta","session_id":"ecff10427fb34302a879842938ef7886","seq":15,"request_id":"answer-2","generation_id":"g2","payload":{"text":"Rebase replays commits on a different base."}}
{"version":1,"type":"answer.delta","session_id":"ecff10427fb34302a879842938ef7886","seq":16,"request_id":"answer-2","generation_id":"g2","payload":{"text":" Replayed commits have new IDs, so coordinate before rebasing shared branches."}}
{"version":1,"type":"answer.metrics","session_id":"ecff10427fb34302a879842938ef7886","seq":17,"request_id":"answer-2","generation_id":"g2","payload":{"technical_retrieval_ms":0.8,"professional_retrieval_ms":null,"context_ms":34.1,"first_visible_ms":610.2,"generation_ms":1020.4,"end_to_end_ms":1056.1,"question_understanding_ms":0.6}}
{"version":1,"type":"answer.completed","session_id":"ecff10427fb34302a879842938ef7886","seq":18,"request_id":"answer-2","generation_id":"g2","payload":{}}
{"version":1,"type":"session.stopped","session_id":"ecff10427fb34302a879842938ef7886","seq":19,"request_id":"stop-1","payload":{"reason":"requested"}}
```

## Validação manual

Smoke test que solicita uma resposta antes de iniciar e depois encerra, sem
acessar o modelo ou a captura.

```bash
printf '%s\n' \
  '{"version":1,"type":"answer.request","request_id":"early"}' \
  '{"version":1,"type":"session.stop","request_id":"stop"}' \
  | uv run interview-copilot live --json
```

Para uma sessão com áudio, inicie o LM Studio, compile o CLI Swift se necessário
e mantenha stdin aberto. Envie cada comando do exemplo somente depois do
evento correspondente.

```bash
swift build --package-path swift-capture
uv run interview-copilot live --json --profile mobile --language en-US --auto-question
uv run interview-copilot live --profile mobile --language en-US
```
