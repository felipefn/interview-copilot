# Transcription Reliability & Root Cause Analysis

**Causa raiz inconclusiva.** O sintoma reapareceu em 2 de 6 reproduções
curtas sem LLM e com telemetria desligada. Todas as 33 reproduções com
telemetria tiveram final correspondente, inclusive 12 com `afplay`.
A mudança entregue é instrumentação opt-in. Nenhuma correção funcional
ou reinicialização periódica foi aplicada.

## Evidência da sessão original

Foram lidos o relatório anterior e os quatro arquivos brutos solicitados.
O [extrato da baseline](baseline.json) registra os SHA-256 dos cinco arquivos,
além das amostras e eventos adjacentes aos clipes. Todos os tempos desta
seção são relativos ao início da janela de prática.

| Clipe primário | Reprodução | Último final antes da reprodução | Primeira transcrição posterior |
|---|---:|---|---|
| 49 · proteção de dados locais | 47:59,940–48:04,907 | Segmento 67 em 47:04,626 | Parcial do segmento 68 em 49:00,730. Final em 49:04,631 |
| 56 · risco de confiabilidade perto do lançamento | 54:59,963–55:04,686 | Segmento 74 em 54:05,113 | Parcial do segmento 75 em 56:01,207. Final em 56:06,060 |
| 60 · validação de uma estratégia de cache | 58:59,930–59:04,353 | Segmento 78 em 58:05,108 | Nenhum evento antes do encerramento em 60:00,014 |

- **49.** A geração g53 terminou 51,48 s antes do clipe. O driver chegou à
  etapa de cancelamento em 48:12,910. Como nenhuma geração estava ativa,
  não enviou cancelamento. O clipe 50 transcreveu e produziu g54 normalmente.
- **56.** A geração g59 terminou 50,40 s antes do clipe. Na janela seguinte
  o clipe 57 produziu g60 e um seguimento produziu g61. A captura seguiu com
  os mesmos PIDs.
- **60.** A geração g63 foi cancelada 50,37 s antes do clipe. A sessão aceitou
  o comando de encerramento, que chegou ao backend 55,12 s após terminar a
  reprodução. A ausência persistiu até o fechamento do stream.

Em nenhum dos três casos houve geração ativa durante a reprodução. As
amostras de recursos, a cada 15 s, mantiveram Python 90957 e Swift Capture
90959 antes e depois de cada reprodução. O RSS do Swift Capture ficou,
respectivamente, em 34.992–35.008 KiB, 35.952–36.000 KiB e
36.464–36.496 KiB. A CPU de captura estava em 2,9–3,0%, 3,0% e 3,9–4,0%
nas amostras adjacentes. A capacidade de memória livre reportada pelo
macOS estava entre 87% e 89%. As amostras, por cadência, não medem picos
durante o clipe.

Os finais dos clipes 50 e 57 voltaram a uma posição no relógio de áudio
compatível com o instante civil de reprodução, inclusive após as lacunas.
O primeiro parcial pode carregar o começo provisório de um segmento bem
anterior ao início real da fala. Para mapear o clipe, usei o final e seu
instante de chegada. A baseline observa o sucesso do processo reprodutor
e o consumidor do protocolo Live. Faltam contadores entre essas pontas.
Os dados não localizam a causa em Core Audio, no conversor, no
SpeechAnalyzer ou na comunicação.

## Telemetria opcional

Defina `IC_TRANSCRIPTION_TRACE_DIR` para um diretório local existente.
Cada processo escreve seu próprio JSONL com permissão `0600`. Swift e
Python usam `CLOCK_UPTIME_RAW` no macOS, assim como o orquestrador. São
registrados tipos de evento, IDs, estados, horários, contadores e picos
normalizados. Esses arquivos não contêm áudio, texto transcrito, prompts
ou dados profissionais. O stdout continua usando os schemas existentes.

| Estágio | Registro |
|---|---|
| Reprodutor | Horários de lançamento e término, PID, status e, no controle com `afplay`, se o PID apareceu com saída ativa no catálogo Core Audio |
| HAL | Buffers e frames, picos em amostras de 250 ms, buffers acima de 0,0001 do fundo de escala, intervalo entre callbacks, épocas, falhas e diferenças entre sample times válidos |
| Fila e conversor | Cópias malsucedidas, aceites, consumos, descartes, limite superior observado da fila, chamadas ao conversor e saídas vazias/com erro |
| SpeechAnalyzer | Formato, frames e sinal dos buffers entregues à sequência, início e fim das tarefas, resultados parciais e finais |
| JSONL | Emissão Swift, leitura/deduplicação Python, emissão Live e leitura do driver, correlacionadas por segmento e sequência |

O callback atualiza contadores atômicos e calcula o pico sem fazer I/O
ou adquirir o lock de escrita. A persistência ocorre no amostrador ou
nas tarefas de resultados, fora do callback. As leituras separadas dos
contadores dão uma estimativa instantânea da profundidade; o pico da fila
usa `remainingCapacity` devolvido pelo `AsyncThrowingStream`.
A amostra pode incluir até uma janela de 250 ms em cada borda do clipe.
O nível da fonte é observável no tap, e o catálogo de processos comprova
atividade do cliente, sem acesso ao PCM anterior à saída do Core Audio.
A sequência mede a entrega de buffers à API, que é distinta do estado
interno de processamento do framework.

## Reprodução e atribuição individual

O roteiro usa os clipes originais 49, 56 e 60. O controle sem LLM passa
por captura, conversão, reconhecimento, detector e protocolo reais,
com um stream vazio no lugar da inferência. Os cenários de concorrência
e cancelamento usam o Qwen 9B local. O driver identifica o final pelo
melhor alinhamento de palavras em memória, exige similaridade de ao
menos 0,66 e cruza o ID do segmento com parciais e pergunta detectada.
O contexto de cada tentativa registra a geração anterior ativa no
início do clipe e o desfecho durante sua reprodução. A contagem total
de gerações não determina cobertura.

O caminho `say` reproduz diretamente sem gravação. Para controlar a
diferença em relação à baseline, `--player afplay` sintetiza apenas o
roteiro de teste em um diretório temporário e remove os arquivos ao
terminar. Nenhum teste grava áudio capturado.

### Primeiras medições

No controle de 54 s sem LLM e sem telemetria, os clipes 56 e 60 da
segunda passagem terminaram com status 0 e não produziram eventos
parciais ou finais até o encerramento. Os quatro anteriores tiveram
final correlacionado e pergunta detectada. Assim, geração simultânea,
cancelamento e uma hora de execução não são condições necessárias
para o **sintoma**. O controle usa `say` diretamente, enquanto a
baseline usava `afplay` com áudio sintético pré-renderizado. A
equivalência entre as causas não foi estabelecida.

Com a telemetria ativa e sem LLM, vieram 6/6 finais correspondentes,
todos com parciais e detecção. Houve 128 eventos observados de ponta a
ponta, 2 buffers de máximo na fila de 128 e zero descartes ou falhas
de conversão. Com intervalos ociosos de 54 s, vieram 3/3 finais
correspondentes e 64 eventos chegaram ao consumidor. Com o Qwen 9B
gerando, os seis clipes começaram com outra resposta ativa, e todos
tiveram final correspondente e detecção. Os 345 eventos observados
chegaram às quatro fronteiras do protocolo.

| Sem LLM, `say` | Telemetria desligada | Telemetria ligada |
|---|---:|---:|
| Finais e detecções correlacionados | 4/6 | 6/6 |
| Início da reprodução → primeiro parcial, P50 | 1.319,41 ms | 1.633,42 ms |
| Término da reprodução → final, P50 | 720,62 ms | 695,07 ms |
| CPU do Swift Capture, mediana | 3,8% | 4,6% |
| RSS do Swift Capture, mediana | 23,73 MiB | 24,06 MiB |

A CPU amostrada subiu 0,8 ponto percentual, e o RSS mediano subiu
0,33 MiB nesta comparação curta. As medianas de latência incluem
somente os clipes que transcreveram. Como as amostras diferem em
cobertura e foram coletadas em série, esses números não isolam o
overhead causal da instrumentação nem indicam que ela corrigiu a falha.

No cenário de cancelamento, as seis respostas anteriores foram canceladas
durante a reprodução dos respectivos clipes. Os seis clipes mantiveram
parciais, final correspondente e detecção. Houve um sétimo cancelamento
ao encerrar a sessão. Os 343 eventos de transcrição chegaram ao consumidor.
Os 14.364 callbacks amostrados tiveram sample time válido. Não houve
lacunas, sobreposições ou descartes. O pico de fila foi 7 de 128 nesse
cenário. Na sessão de concorrência sem cancelamento manual, o pico foi 2.

No controle de 167,39 s com `afplay`, os 12 PIDs de reprodução foram
vistos no catálogo Core Audio com saída ativa. O HAL recebeu 8.034.304
frames. Os 15.692 callbacks tinham sample time válido e o pico HAL por
clipe ficou entre 0,719 e 0,858 do fundo de escala. Todos os 12 clipes
tiveram parcial, final correspondente e detecção. Houve 257 eventos
entregues, e a fila não chegou a acumular um buffer de acordo com o
`remainingCapacity` observado nesse controle.

Somando os cinco cenários instrumentados, 1.137 resultados passaram pelo
produtor Swift, consumidor Python, produtor Live e consumidor do driver.
Não houve eventos perdidos entre as fronteiras, segmentos finais
duplicados ou erros de renderização, cópia ou conversão. Os cinco
processos de captura terminaram com status 0 após registrar o encerramento
do analisador e da tarefa de resultados. O RSS máximo observado foi
24,98 MiB no cenário de cancelamento. O teste mais longo desta etapa
durou menos de três minutos, portanto não valida o crescimento observado
na sessão de 60 minutos.

[Resultados por clipe em CSV](runs/matrix01/per-clip.csv) ·
[Resumo por execução em JSON](runs/matrix01/analysis.json)

## Hipóteses remanescentes

| Hipótese | Evidência e próximo discriminador |
|---|---|
| Reprodução sem sinal no tap, por ausência de saída ou por rota de áudio | O status 0 do reprodutor acompanha todas as ausências antigas e do controle sem telemetria. Na próxima falha, cruzar cliente ativo e contagem de frames com pico HAL. Atividade do cliente, por si só, não certifica o sinal. |
| Descontinuidade, descarte ou perda entre HAL e a entrada do analisador | A baseline não mede buffers. Os controles com telemetria preservaram o sinal e não registraram descartes. Divergência entre contadores de HAL, fila e conversão ajudará a localizar esse caso quando houver reprodução afetada. |
| Sinal chega à sequência, mas o reconhecimento não produz resultado | Só ficará sustentada para um clipe afetado se houver sinal correlacionado também na entrada do analisador, com tarefa ativa e sem resultados parciais ou finais. A baseline não permite essa comparação. |
| Resultado existe, mas é suprimido ou perdido na comunicação | Os controles entregaram 1.137 eventos sem perdas e os dois clipes afetados da baseline com vizinhos posteriores recuperaram na mesma sessão. Ausência no consumidor final, isoladamente, não distingue silêncio de deduplicação no consumidor. Os novos IDs, timestamps e sequências permitem essa distinção. |

O detector e a geração concorrente ficaram a jusante do sintoma observado.
Prolongar a reprodução instrumentada na mesma saída, idealmente sem áudio
de outros aplicativos, é o próximo teste para obter um clipe afetado
completo na telemetria. Até isso ocorrer, o sucesso dos controles curtos
não encerra o problema de estabilidade. A nova comparação de 60 minutos
fica condicionada a uma correção sustentada por evidência.

## Validação do código

- 198 testes Python. O novo teste comprova que parcial e final mantêm o
  protocolo e que o arquivo auxiliar omite a fala.
- 5 testes Swift Capture. Os testes novos cobrem lacunas, sobreposições e
  reinício da comparação após timestamp inválido.
- 31 testes Swift App, incluindo o teste opt-in com áudio real, cancelamento
  e Qwen 9B. A geração concluída teve 0,758 s até conteúdo visível e 3,629 s
  ponta a ponta. Esse teste reproduziu uma pergunta diferente da matriz.
- Os cinco SHA-256 originais foram recalculados ao final e permaneceram
  idênticos ao extrato inicial.

[Log Python](runs/matrix01/swift-opt-in/python-tests.log) ·
[Log Swift Capture](runs/matrix01/swift-opt-in/capture-tests.log) ·
[Log Swift App](runs/matrix01/swift-opt-in/app-tests.log)

## Comandos

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
swift build --package-path swift-capture
.venv/bin/python evaluation/transcription-reliability/baseline.py
base=evaluation/transcription-reliability/runs/recheck
.venv/bin/python evaluation/transcription-reliability/replay.py "$base/none-off" --repeats 2
.venv/bin/python evaluation/transcription-reliability/replay.py "$base/none-on" --trace --repeats 2
.venv/bin/python evaluation/transcription-reliability/replay.py "$base/long-silence" --trace --gap 54
.venv/bin/python evaluation/transcription-reliability/replay.py "$base/busy" --trace --mode busy --repeats 2
.venv/bin/python evaluation/transcription-reliability/replay.py "$base/cancel" --trace --mode cancel --repeats 2
.venv/bin/python evaluation/transcription-reliability/replay.py "$base/afplay" --trace --player afplay --repeats 4 --gap 8
.venv/bin/python evaluation/transcription-reliability/analyze.py "$base"
```

Execute os cenários em série com os demais aplicativos sem som. Os
resultados numéricos ficam em `runs/`, ignorado pelo Git, com uma linha
por clipe no CSV, observações de recursos e eventos intermediários.
