# Controlled Transcription Reproduction

**Resultado inconclusivo para a causa raiz e para o efeito da
instrumentação sobre a falha.** Os 60 clipes foram reconhecidos,
20 em cada condição. A execução durou 827,91 s (13 min 48 s) e
parou ao atingir o limite de clipes, sem LLM.

## Protocolo

A avaliação anterior observou 4/6 clipes reconhecidos com telemetria
desligada e 33/33 nos cenários instrumentados. Esses resultados vieram de
condições distintas e não permitem atribuir a diferença à instrumentação.
Os clipes omitidos na repetição curta eram repetições dos clipes 56 e 60.
[Relatório anterior](../transcription-reliability/REPORT.md)

O crossover usa seis sessões com ordem **A B C C B A**. Cada sessão tem
dez clipes na sequência **49, 56, 60, 56, 60**, repetida duas vezes. Cada
condição aparece uma vez em cada metade e tem a mesma posição média
na ordem. As pausas de 5 e 30 segundos, medidas após a reprodução, se
repetem na mesma posição em todos os braços. A execução é toda sem LLM,
com o tap global, SpeechAnalyzer local em inglês e o detector existente.
O limite é de 60 clipes ou 30 minutos. Um clipe sem final correspondente
em B ou C encerra a série para preservar a evidência; em A, o driver
registra a ocorrência e continua.

| Condição | Arranjo |
|---|---|
| A | Telemetria da cadeia de captura desativada. O reprodutor e o consumidor mantêm os mesmos marcadores usados nos outros braços. |
| B | RMS agregado, contadores e timestamps essenciais. Amostragem de áudio a cada segundo. Swift e Python mantêm até 8.192 registros por processo em memória e escrevem no encerramento. Um registro de omissão informa se o limite foi excedido. |
| C | Telemetria completa com amostragem de 250 ms, picos e escrita por evento, acrescida do mesmo cálculo RMS de B para permitir comparação de energia. |

Um único conjunto de arquivos de fala sintética, gerado em diretório
temporário e validado por SHA-256, alimenta todas as sessões.
O reprodutor de teste usa o mesmo player, volume 1,0 e dispositivo de
saída nas três condições. O tap no mixer do reprodutor contabiliza
frames e energia PCM e confirma a conclusão do playback pela API
`.dataPlayedBack`. Isso observa atividade de áudio antes da saída
física, sem usar o retorno do processo como única evidência. O driver
interrompe a matriz se detectar mudança do dispositivo ou erro do
reprodutor. Os arquivos temporários são fala sintética de teste,
removida ao encerrar. A captura nunca é gravada.

O consumidor compara as palavras do final e da pergunta original em
memória e registra somente a similaridade, os IDs e os tempos.
Resultados sem final correspondente são classificados como ausência
de eventos ou eventos presentes sem correspondência. A janela de
decisão considera até dois segundos após o fim do processo reprodutor.
Os arquivos de diagnóstico não contêm PCM ou transcrições.

## Revisão de sincronização

- A preparação do SpeechAnalyzer e dos assets termina antes de abrir o tap.
  A unidade HAL inicia antes de construir a sequência de conversão e
  iniciar as tarefas do analisador e de resultados. A fila preexistente,
  de 128 buffers, faz essa transferência. A sonda não altera essa ordem
  nem adiciona barreiras no caminho de produção.
- O driver espera a mensagem de início de captura e mais 500 ms nas três
  condições. Essa mensagem precede o agendamento das tarefas e não
  é sinal formal de prontidão do reconhecedor. Em B e C, os timestamps
  de início das tarefas são comparáveis ao primeiro sinal do mixer.
- Os timestamps usam `CLOCK_UPTIME_RAW` no Swift e Python. A continuidade
  HAL usa o sample time de cada callback válido e a quantidade pedida
  de frames. O delta cumulativo no intervalo do clipe indica lacunas,
  sobreposições e descartes. Bordas de um segundo em B e 250 ms em C
  podem incluir silêncio adjacente.
- A métrica de frames na sequência mostra a entrega ao consumidor da
  sequência do SpeechAnalyzer. O estado interno do framework não é
  observável pela sonda. Um processo vivo ou um contador acumulado
  sozinho não certifica conteúdo de áudio específico.
- A telemetria mínima evita escrita e codificação JSON por evento durante
  o playback, mas ainda coleta metadados, acessa o relógio e calcula
  energia. A ausência recorrente só em A, se observada, justificaria
  investigação adicional de interferência sem confirmar uma corrida.

## Resultados

| Condição | Finais correspondentes | Sem evento | Com eventos sem correspondência | P50 até o parcial | P50 após reprodução até o final |
|---|---:|---:|---:|---:|---:|
| A · desligada | 20/20 | 0 | 0 | 1.112,62 ms | 808,21 ms |
| B · mínima | 20/20 | 0 | 0 | 1.076,64 ms | 773,05 ms |
| C · completa | 20/20 | 0 | 0 | 1.070,63 ms | 734,52 ms |

O parcial foi medido desde o lançamento do reprodutor. O final usa como
referência o encerramento do processo de reprodução. O mixer mediu
RMS de 0,168 a 0,183 em cada condição, e o dispositivo de saída 74
permaneceu o mesmo. B manteve os dois arquivos de diagnóstico com zero
bytes enquanto o primeiro bloco reproduzia áudio e escreveu os dados
no encerramento. C escreveu durante a reprodução conforme o protocolo.

Nos 40 clipes instrumentados, foram observados 424 resultados em B
e 424 em C. Os mesmos totais apareceram na emissão Swift, no recebimento
Python e na emissão Live. Houve sinal no HAL e na sequência do analisador
em todos esses clipes. B e C tiveram zero lacunas no sample time,
zero erros de renderização e zero descartes nas janelas dos clipes.
O maior pico observado da fila foi 2 buffers em B e 1 em C, dos 128
permitidos. No primeiro clipe de cada bloco instrumentado, o analisador
e o leitor de resultados entraram em execução cerca de 699–709 ms antes
do primeiro sinal medido no mixer. A preparação com 500 ms de espera
controla a condição inicial, mas limita conclusões sobre fala logo na
abertura de uma sessão normal.

As pequenas diferenças de latência são descritivas. O teste usa duas
sessões por condição, com clipes repetidos, e as janelas de RMS são
mais largas em B do que em C. Não houve uma perda nos braços A, B ou C
para demonstrar que a instrumentação a evita ou para localizar o defeito.
O novo reprodutor é comum aos três braços e é diferente de `say`
direto e `afplay` usados anteriormente. Uma falha no ambiente anterior
por diferenças de rota ou de reprodução continua possível.

Uma tentativa de montagem foi encerrada antes de uma medição válida
porque o callback do mixer herdava o isolamento do executor Swift.
A correção nessa tentativa foi restrita ao reprodutor de teste, que
passou a declarar seus callbacks `@Sendable`.

[JSON da matriz](runs/crossover-02/results.json) ·
[CSV por clipe](runs/crossover-02/clips.csv) ·
[Configuração e hashes das fixtures](runs/crossover-02/protocol.json)

## Decisão e validação

**Prosseguir com o desenvolvimento e manter a falha de transcrição aberta.**
Preservar B como opção para sessões de prática, com encerramento
normal para recuperar a trilha, e usar C quando a gravação imediata
dos diagnósticos for necessária. Uma ocorrência capturada deverá ser
correlacionada com o sinal do reprodutor e as contagens nas fronteiras
antes de alterar o pipeline. Nenhuma correção funcional foi aplicada.

Passaram 199 testes Python e 6 do Swift Capture. A suíte Swift App
teve 30 testes aprovados e um opt-in de áudio com Qwen 9B pulado. Os
novos testes cobrem a retenção temporária dos diagnósticos, timestamps
originais e o cálculo de energia RMS.
[Python](runs/crossover-02/python-tests.log) ·
[Swift Capture](runs/crossover-02/swift-capture-tests.log) ·
[Swift App](runs/crossover-02/swift-app-tests.log)

Os artefatos anteriores foram preservados.
[Checksums anteriores](previous-artifacts.sha256)

## Reproduzir

A partir da raiz do repositório, com as permissões de gravação de áudio
do sistema habilitadas e os demais aplicativos sem som.

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
swift build --package-path swift-capture
xcrun swiftc -target arm64-apple-macosx26.0 -parse-as-library -swift-version 6 \
  evaluation/controlled-transcription/PlaybackWitness.swift -o swift-capture/.build/playback-witness
.venv/bin/python evaluation/controlled-transcription/run.py evaluation/controlled-transcription/runs/recheck
```

Durante prática, `IC_TRANSCRIPTION_TRACE_DIR` ativa a telemetria opt-in,
e `IC_TRANSCRIPTION_TRACE_MODE=minimal` seleciona a versão acumulada.
O modo mínimo requer encerramento normal para gravar a trilha em
memória. O relatório do crossover tem uma linha por clipe no CSV,
incluindo o RMS da origem e, nos braços instrumentados, as fronteiras
de captura, conversão e IPC.
