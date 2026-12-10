# Stability & Reliability Testing
## Parecer para a versão 1.0

A sessão de uma hora chegou ao encerramento normal, persistiu 63 gerações e
liberou o backend Python e o Swift Capture. O teste encontrou três perguntas
sem qualquer evento de transcrição no último terço. Os três clipes
transcreveram normalmente na repetição curta. A perda intermitente de
entrada precisa ser investigada antes do empacotamento para a versão 1.0.

## Ambiente e configuração

- 10 de dezembro de 2026, Mac16,7 com 48 GiB de memória unificada, macOS 26.7.3
  (25G342), LM Studio 0.4.30+2. O commit do ambiente está em
  [environment.json](runs/audio-60m/environment.json).
- Qwen3.5 9B MLX local, API nativa, template local com thinking desativado,
  temperatura 0, limite de 384 tokens de saída e janela de 8.192 tokens.
- Perfil Mobile, estilo Natural, RAG adaptativo com BM25, normalização
  técnica, detecção automática com silêncio de 850 ms, histórico habilitado
  apenas para a sessão de avaliação e contexto profissional fictício.
- O replay usa transcrição, detector, pipeline, streaming e persistência de
  produção. A fala do roteiro foi sintetizada pelo macOS e reproduzida via
  `afplay`, passando por saída de áudio, tap global e SpeechAnalyzer reais.
  O processo é um driver Swift com `SessionViewModel` e
  `BackendProcessClient`, sem a janela SwiftUI. Uma instância SwiftUI
  independente apareceu nas amostras e está rotulada como tal.
- A janela programada foi de 3.600 s no relógio monotônico. A diferença entre
  os timestamps civis gravados foi de 3.599,96 s. Houve 244 amostras de recursos
  em cadência de 15 s, incluindo preparação e encerramento.

## Carga de trabalho

Foram 60 clipes primários e 9 extras, somando 63 perguntas e 6 afirmações.
Os primários incluíram 11 básicos, 11 avançados, 10 compostos, 7
comportamentais, 6 afirmações, 6 cenários de cancelamento, 5 de concorrência
e 4 de seguimento. O roteiro está em [questions.tsv](questions.tsv).

A captura registrou 1.083 eventos parciais e 78 finais. O detector emitiu 63
eventos no total, incluindo 7 adiados; 8 clipes extras começaram com geração
ativa. O total de detecções não equivale à cobertura do roteiro, porque a
fonte global também capturou eventos no intervalo entre os clipes. Na análise
por janela, os clipes primários 49, 56 e 60 passaram sem parcial, final ou
detecção, mesmo observando o intervalo até o próximo clipe. Nenhuma das
seis janelas de afirmação teve uma detecção próxima ao clipe. Uma detecção
ocorreu cerca de 44 s após uma afirmação, fora da janela de atribuição, sem
identificação confirmada da origem.

Das 63 gerações iniciadas, 58 foram concluídas e 5 canceladas. Não houve
erros reportados, desfechos duplicados ou gerações sem desfecho. Nas cinco
tentativas de cancelamento que encontraram geração ativa, duas ações
consecutivas produziram um comando e um desfecho por geração. O sexto
cenário coincidiu com um clipe sem transcrição.

Na repetição de 90 s, os três clipes foram transcritos e detectados. O clipe
do teste curto de GPU coincidiu com o fim ocioso desse controle e produziu
uma quarta detecção no controle global, fora das janelas dos três clipes.
Seu cancelamento ocorreu no encerramento programado. A sobreposição
também impede atribuir a atividade agregada da GPU a uma única geração.
[Controle curto](runs/late-clip-control/summary.json)

O replay sintético acelerado, separado, passou revisões parciais, finais e
duplicatas ao detector e ao gerenciador de contexto. Detectou 63 de 63
perguntas, sem falsos positivos ou duplicações nas seis afirmações. Esse
resultado cobre apenas texto de fixture e relógio simulado.
[Eventos reais](runs/audio-60m/events.jsonl) · [Replay sintético](runs/audio-60m/synthetic.json)

## Latência real

Tempos em milissegundos. Os percentis usam o método de posição mais próxima
por ordem estatística (`ceil(p × n)`). A transcrição usa o tempo de
reprodução do clipe e o recebimento de eventos; é uma aproximação que inclui
processo de reprodução, buffering e transporte, sem alinhamento palavra a
palavra. As janelas com dois clipes foram excluídas dessa atribuição. O
limite de atribuição foi cinco segundos depois da reprodução em cada
janela; eventos fora dela permanecem nos dados brutos. Na geração, a
latência ponta a ponta começa no acionamento do backend e não inclui a fala
nem a detecção anterior ao acionamento.

| Medida | n | P50 | P95 | P99 |
|---|---:|---:|---:|---:|
| Início do clipe → primeiro parcial | 48 | 1.031,31 | 1.467,48 | 1.634,15 |
| Fim do clipe → primeiro final | 48 | 120,90 | 700,91 | 1.172,64 |
| Fim do clipe → primeira detecção | 42 | 109,94 | 716,98 | 1.172,83 |
| Final do segmento correspondente → detecção | 42 | 0,15 | 0,17 | 852,26 |
| Retrieval técnico | 58 | 0,29 | 1,56 | 2,04 |
| Retrieval profissional | 58 | 0,03 | 0,13 | 0,15 |
| Context Builder | 58 | 23,17 | 65,72 | 78,60 |
| Primeiro conteúdo visível | 58 | 1.731,31 | 5.003,52 | 5.758,58 |
| Geração | 58 | 4.067,75 | 8.511,86 | 9.567,57 |
| Ponta a ponta | 58 | 4.085,52 | 8.563,41 | 9.580,79 |

Comparação por terços, com **n; P50 / P95 / P99** em milissegundos.

| Medida | Início | Meio | Fim |
|---|---:|---:|---:|
| Fim do clipe → primeiro final | 18; 168,64 / 1.172,64 / 1.172,64 | 17; 46,79 / 700,91 / 700,91 | 13; 257,76 / 716,84 / 716,84 |
| Fim do clipe → detecção | 16; 168,78 / 1.172,83 / 1.172,83 | 15; 46,94 / 701,08 / 701,08 | 11; 257,93 / 716,98 / 716,98 |
| Primeiro conteúdo visível | 20; 951,56 / 5.065,15 / 5.758,58 | 20; 1.821,53 / 3.677,53 / 3.688,35 | 18; 1.656,83 / 4.431,82 / 4.431,82 |
| Geração | 20; 3.694,71 / 8.785,66 / 9.567,57 | 20; 4.414,16 / 6.300,69 / 6.336,48 | 18; 3.978,80 / 7.617,01 / 7.617,01 |
| Ponta a ponta | 20; 3.710,48 / 8.829,90 / 9.580,79 | 20; 4.434,78 / 6.356,52 / 6.385,92 | 18; 4.012,67 / 7.697,59 / 7.697,59 |

A cauda P95 da geração e da latência ponta a ponta ficou abaixo da do início
no último terço. Não se observou degradação monotônica nas gerações
concluídas. Essa amostra exclui as ausências de transcrição e os cancelamentos,
e os terços têm mistura de perguntas diferente. Com essas amostras pequenas,
o P99 por terço coincide com o máximo. O tamanho do prompt (tokenizer real do
modelo) teve P50 de 366, 781 e 952 tokens por terço e máximo de 2.056 no total.
Nos 58 pares gerados, o tamanho do prompt teve correlação exploratória de
Pearson de 0,781 com primeiro conteúdo e 0,708 com ponta a ponta; entradas
mais complexas e respostas maiores podem covariar. O snapshot enviado para
preparação teve mediana de 2, 2 e 1 segmentos por terço, com máximo de 8.
A retenção local recente, amostrada em eventos, teve mediana de 2 segmentos
em todos os terços e máximo de 9. O buffer que alimenta a apresentação do
app separadamente manteve 78 segmentos ao final (4.173 bytes de texto).

[JSON com todos os percentis por terço](runs/audio-60m/summary.json) ·
[Latências por geração](runs/audio-60m/latency.csv) ·
[Medições por clipe](runs/audio-60m/clips.csv) ·
[Contexto e tokens](runs/audio-60m/prompt-context.csv)

## Recursos

| Medição durante a janela | P50 início | P50 meio | P50 fim | Máximo |
|---|---:|---:|---:|---:|
| Python RSS (MiB) | 69,19 | 69,30 | 69,42 | 69,50 |
| Swift Capture RSS (MiB) | 27,13 | 31,78 | 34,45 | 35,72 |
| Driver Swift Core RSS (MiB) | 12,11 | 12,31 | 12,47 | 12,56 |
| LM Studio e auxiliares, soma RSS (MiB) | 1.216,17 | 1.235,86 | 1.231,52 | 1.326,89 |
| SwiftUI independente, RSS (MiB) | 183,14 | 191,44 | 191,09 | 191,63 |
| Capacidade de memória livre reportada pelo macOS (%) | 87 | 87 | 89 | 89 |
| SQLite e arquivos auxiliares (KiB) | 84 | 176 | 272 | 304 |

O indicador do macOS teve mínimo de 70%. Houve 385 pageouts adicionais
no contador global entre o começo da coleta e a última amostra; não há
atribuição desses eventos a um processo. Houve um Python e um Swift Capture
durante a janela, além de 7–8 processos atribuídos ao LM Studio. Os picos de
CPU amostrados foram 2,7% (Python), 4,8% (Swift Capture), 2,7% (driver) e
92,7% (grupo LM Studio). A cadência de 15 s pode perder picos breves. O
total de processos visíveis oscilou entre 708 e 751.

O LM Studio já estava carregado quando a sessão começou, portanto não há
estimativa de custo de carregamento frio. RSS somado pode contar páginas
compartilhadas e não detalha o uso de memória da GPU. Python, driver e
LM Studio ficaram estáveis depois da preparação nesta amostra. O aumento
gradual de RSS no Swift Capture justifica repetir o teste com rastreamento
de alocações e tempo maior. Uma execução não distingue vazamento de caches
ou retenção do SpeechAnalyzer. O crescimento de SQLite acompanhou as novas
gerações. A instância SwiftUI observada é independente, trocou de PID
durante a janela e não constitui medição da UI sob a carga do replay.

A utilização da GPU não foi coletada na sessão de 60 minutos. Em uma
verificação separada de 30 s, o contador agregado de `ioreg` teve 30
amostras, com mediana de 0% e máximo de 98%. A série inclui o intervalo
ocioso e pode incluir atividade de outros processos. O uso desse contador
foi incorporado ao coletor das próximas execuções.
[Verificação de GPU](runs/gpu-smoke/resources.csv)

[Recursos brutos em JSON](runs/audio-60m/resources.json) ·
[CSV de recursos](runs/audio-60m/resources.csv) ·
[Contexto bruto](runs/audio-60m/prompt-context.jsonl)

## Falhas e recuperação

| Cenário | Evidência | Resultado |
|---|---|---|
| Conexão SSE interrompida | Cliente HTTP real e servidor SSE descartável em loopback; fonte de entrada simulada | `answer_failed` não fatal. Novos eventos de captura foram aceitos. O processo LM Studio principal permaneceu em execução. |
| Timeout durante geração | Mesmo arranjo, leitura configurada para 200 ms e stream estagnado | `LLMTimeoutError` em 207,74 ms no cliente; a sessão mostrou o mesmo erro genérico da desconexão. |
| Aplicativo de áudio fechado | Dois bundles descartáveis, Core Audio real, fonte individual | Código 76 após a janela de reconexão, com mensagem de desconexão. O tap selecionado não assumiu o RMS da outra fonte. |
| Reabertura da fonte | Mesmo bundle reaberto após 0,8 s | RMS voltou e a captura continuou. Teste adicional em live transcreveu a fala pela fonte solicitada. |
| Backend Python encerrado | `SIGKILL` no PID de um replay separado, após retrieval e durante geração | ViewModel em erro, status 9. Swift Capture reaped, sessão e geração arquivadas como interrompidas. |
| Cancelamento repetido | Sessão real de 60 minutos e testes de protocolo | Um comando efetivo por geração ativa, cinco cancelamentos e sem desfechos duplicados. |
| Fechamento da janela SwiftUI | Caminho de shutdown exercitado por testes do Core. A automação de UI do macOS retornou desabilitada. | Fechamento físico durante geração pendente de validação manual. |
| JSON inválido, incompleto e fragmentado | Suítes existentes Python e Swift | Validação, rejeição de quadros inválidos e encerramento cobertos. |
| Sessões consecutivas | Replays reais separados e três sessões Demo seguidas no mesmo ViewModel | Sessões encerradas; a sequência Demo validou desligado → ligado → desligado. |
| Interrupção na escrita | Subprocesso SQLite descartável terminado a meio de transação, mais teste Swift de recuperação do store | `integrity_check=ok`, checkpoint confirmado e estado interrompido recuperável. O teste do motor não simulou um kill precisamente dentro de uma escrita do app. |

[Desconexão e timeout](runs/verification/isolated-faults.json) ·
[Captura por aplicativo](runs/verification/audio-source.log) ·
[Queda do backend](runs/backend-killed/kill-result.json)

## Privacidade e Backend Diagnostics

- A prova descartável em Swift confirmou que a primeira sessão com histórico
  desligado não criou banco, que a terceira sessão após opt-out não foi
  acrescentada e que a exclusão removeu a sessão. O marcador sintético de
  feedback não foi encontrado no arquivo principal após exclusão. Markdown
  e JSONL, com e sem anonimização, não incluíram a credencial sintética.
- O histórico da sessão longa passou em `integrity_check` e
  `foreign_key_check`, com 1 sessão, 63 perguntas e 63 gerações. O diretório
  usava `0700` e o banco `0600`. Restou apenas `.lock` ao lado do banco
  após encerramento normal. A telemetria coleta contagens, estados e
  tempos, sem texto de pergunta, resposta, currículo, descrição ou prompt.
  O banco privado do replay pode conter fala capturada fora do roteiro.
- No SQLite descartável, um journal de 4.616 bytes permaneceu após a queda
  e continha texto da fixture, mesmo com a leitura posterior íntegra.
  `secure_delete` e permissões mitigam exposição no banco principal.
  Journals, snapshots APFS, backups, cópias exportadas e texto livre
  anonimizado ainda precisam ser tratados como potencialmente sensíveis.
- O catálogo nativo marcou Qwen 9B como carregado e Nomic v1.5 como
  disponível, sem instância carregada na consulta. O botão Check Backend
  consulta o modelo de geração, mas não testa a rota de embeddings ou o
  funcionamento do provider. O replay Mobile usou BM25; embeddings não
  fizeram parte da carga de uma hora.
- A revisão do botão confirmou leitura e existência de candidato/vaga, mas
  o parsing ocorre ao iniciar o pipeline. A fonte selecionada é verificada
  no início da sessão, e falhas do tap ou de permissão podem surgir após
  a verificação de caminhos e catálogo. O candidato e a vaga fictícios
  foram aceitos pelo parser de produção; a prova separada confirmou uma
  fonte app válida, reaberta e depois desconectada.

[Auditoria de privacidade](runs/verification/privacy.log) ·
[Diagnósticos e integridade](runs/verification/diagnostics.json)

## Prioridades antes do empacotamento

| Prioridade | Achado | Recomendação |
|---|---|---|
| P0 | Nenhum observado no escopo executado | Manter como critérios de liberação uma sessão longa sem perda silenciosa e o encerramento pela janela real. |
| P1 | Três clipes ficaram sem transcrição no terço final, embora `afplay` tenha terminado normalmente. O detector nunca recebeu os respectivos segmentos. | Repetir em saída isolada, com medição de buffers/RMS por clipe e marcadores de entrada e saída do SpeechAnalyzer. Separar ausência de sinal de descarte ou atraso na transcrição. |
| P1 | Timeout e interrupção SSE têm a mesma mensagem para o usuário. A interface não distingue perda de conexão de geração lenta. | Definir distinção útil ao usuário, preservando a sanitização do protocolo, e retestar recuperação com LM Studio real. |
| P1 | Validação do fechamento da janela real durante geração continua pendente. | Conferir encerramento do app, backend e captura, mais desfecho persistido, seguindo a sequência manual abaixo. |
| P2 | Check Backend pode indicar prontidão com embeddings indisponíveis, perfil profissional inválido ou fonte que deixou de tocar. | Documentar o alcance pré-1.0. Incluir testes direcionados por estratégia e fonte no planejamento seguinte. |
| P2 | RSS do Swift Capture subiu de ~24 MiB a ~36 MiB ao longo de uma sessão. | Repetir com carga constante e várias sessões, coletando alocações. Classificar vazamento apenas se a retenção persistir ou crescer repetidamente. |
| P2 | Um journal após queda pode expor conteúdo a quem já tem acesso ao diretório. | Documentar alcance da exclusão e validar retenção de backups e arquivos auxiliares na revisão de privacidade. |

## Reprodução

Na raiz do projeto, com LM Studio em localhost e o Qwen 9B configurado.

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
swift build --package-path swift-capture
sh evaluation/stability/build-replay.sh
.venv/bin/python evaluation/stability/run.py \
  --replay macos-app/.build/stability-replay \
  --output evaluation/stability/runs/audio-recheck \
  --seconds 3600 --count 60 --interval 15
.venv/bin/python evaluation/stability/summarize.py evaluation/stability/runs/audio-recheck
.venv/bin/python evaluation/stability/synthetic.py evaluation/stability/runs/audio-recheck/synthetic.json
```

Durante o replay da fonte global, deixe os demais aplicativos sem som. O
supervisor mede RSS, CPU, indicadores globais de memória, processos,
arquivos SQLite e, se presente em `ioreg`, a utilização agregada da GPU.
Para testar fechamento manual e recursos com a janela real aberta:

```bash
open "macos-app/.build/Interview Copilot.app"
/bin/ps -axo pid,ppid,rss,%cpu,comm | rg 'InterviewCopilot|swift-capture|python|LM Studio'
```

Ative história em um perfil de prática, selecione a fonte e inicie uma
sugestão. Use Cmd+Q durante o streaming, confira a saída dos processos com
o mesmo comando e reabra o app para inspecionar o desfecho. Para a prova
de término do **LM Studio real**, use uma instância descartável sem outras
sessões. Durante uma geração em outro terminal, identifique o PID do
servidor com `lsof -nP -iTCP:1234 -sTCP:LISTEN` e execute
`kill -KILL PID_DA_INSTANCIA_DE_TESTE`. Confira a mensagem, a continuidade da
captura, a recuperação depois de reabrir o LM Studio e o desfecho no histórico.
A avaliação automatizada exercitou a falha equivalente no transporte em
loopback sem encerrar a instância compartilhada.

Provas isoladas e suítes existentes:

```bash
.venv/bin/python evaluation/stability/faults.py evaluation/stability/runs/fault-recheck
.venv/bin/python evaluation/stability/backend_kill.py evaluation/stability/runs/kill-recheck
.venv/bin/python evaluation/stability/source_checks.py
IC_LMSTUDIO_API_KEY=synthetic-fixture-key macos-app/.build/stability-privacy evaluation/stability/runs/privacy-recheck
uv run python -m unittest discover -s tests
IC_MACOS_LIVE_VALIDATION=1 IC_TEMPERATURE=0 swift test --package-path macos-app
swift test --package-path swift-capture
```

Resultados das suítes existentes: 197 Python, 31 Swift do app (incluindo
captura real opt-in com Qwen 9B, cancelamento e persistência) e 3 Swift
Capture passaram. A sessão de uma hora e as provas não modificaram código
de produção. Os arquivos brutos vivem em `runs/`, ignorados pelo Git.
[Python](runs/verification/python-tests.log) ·
[Swift app](runs/verification/swift-app-live.log) ·
[Swift Capture](runs/verification/swift-capture.log)
