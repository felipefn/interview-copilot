# Live Question & Answer Navigation

## Estado e protocolo

A sessão Live mantém uma lista ordenada de perguntas e um registro observável por geração. A pergunta tem ID, texto original, timestamp relativo ao início da captura, classificação quando enviada pelo detector e estado. Cada geração tem seu próprio ID, texto original do snapshot, pergunta interpretada, intenções, resposta, fontes técnicas, métricas e diagnóstico opcional. O mesmo texto da resposta cresce com os deltas e é mantido após o evento terminal.

O backend v1 envia campos opcionais para identificar a pergunta em `question.detected` e `answer.started`. O ID é derivado da sessão e do primeiro segmento da pergunta. A mesma âncora conserva a linha durante revisões e permite associar várias gerações a uma pergunta. Eventos legados são associados pelo primeiro segmento e recebem um ID local quando necessário. Detecção pode criar uma linha pendente e o pedido manual pode criá-la em `answer.started`. Uma pergunta pendente substituída ou abandonada no encerramento aparece como cancelada, com uma indicação do motivo.

O ViewModel separa a geração ativa da seleção. Deltas e metadados são aplicados ao ID ativo, sequências já processadas são ignoradas e lacunas continuam sendo sinalizadas como erro de protocolo. Os fragmentos do Answer Inspector são montados por geração, inclusive quando chegam durante uma geração posterior. O limite existente de 1 MiB por relatório continua aplicado. Desativar o Inspector limpa seus relatórios e descarta entregas pendentes. A gravação de uma sessão no SQLite usa o mesmo ID da pergunta e tira snapshots do texto da geração durante os checkpoints e no desfecho.

## Comportamento na interface e retenção

A lista Live mostra a pergunta, o tempo decorrido desde o início da captura, a seleção e o estado `Pending`, `Generating`, `Completed`, `Cancelled` ou `Failed`. A seleção pode ser feita pela linha ou pelas ações anterior e próxima. Com várias gerações na mesma pergunta, o seletor de geração permite consultá-las. O painel usa os dados da seleção para o texto original e interpretado, sugestões, fontes, métricas, cópia e Inspector.

Follow Latest acompanha a pergunta mais recente. Selecionar uma anterior fixa a consulta, conta as perguntas posteriores e deixa a geração ativa e a captura continuarem. Return to Latest restaura o acompanhamento e mostra a geração mais recente da última pergunta. A seleção em si é uma operação local do ViewModel.

O buffer é mantido em memória com qualquer configuração de histórico. Stop conserva a última sessão para consulta enquanto a janela está aberta. O próximo Start ou a saída do aplicativo descarta o buffer. Com o histórico ativado, as perguntas e sugestões continuam disponíveis na área History após reabrir o app. Relatórios do Inspector só chegam com opt-in e permanecem em memória até o descarte ou uma exportação explícita. A apresentação de fontes e métricas segue a geração selecionada, e o esquema do SQLite segue compatível com sessões de versões anteriores.

## Validação na janela SwiftUI

Uma compilação descartável da janela de produção usou o perfil AI, Qwen 3.5 9B MLX em LM Studio local, três perguntas sintetizadas pela voz Samantha e a captura de áudio do sistema. O aparelho transcreveu as três perguntas e o backend recebeu pedidos manuais de resposta. A avaliação durou cerca de 78 segundos a partir da captura pronta.

- Após a primeira resposta, a automação enviou eventos de mouse à linha da primeira pergunta na janela SwiftUI enquanto a segunda estava em streaming. A linha fixada manteve a primeira resposta, as fontes, as métricas e o Inspector correspondentes. A lista indicou uma pergunta mais recente.
- A segunda resposta passou de 1 a 1173 caracteres em segundo plano. A terceira pergunta foi capturada e respondida com a primeira seleção ainda fixa.
- Um clique em Return to Latest abriu a terceira resposta e reativou Follow Latest. A seção Displayed answer do Inspector correspondeu à terceira resposta. Stop manteve as três perguntas para consulta. A pasta temporária de histórico permaneceu ausente.

A instrumentação descartável localiza os botões renderizados e envia eventos AppKit à janela. A evidência registra apenas estados, contagens e tempos. [Registro da execução](window-validation.jsonl) · [Instrumentação SwiftUI](NavigationHarness.swift) · [Script de compilação](build-fixture.sh)

Para reproduzir, compile em um novo diretório temporário a partir da raiz do projeto, em uma sessão gráfica do macOS com acesso à síntese de voz, à captura de áudio e ao LM Studio local.

```sh
fixture=$(mktemp -d /private/tmp/ic-navigation.XXXXXX)
sh evaluation/live-navigation/build-fixture.sh "$fixture"
env IC_NAV_DIRECTORY="$fixture" IC_NAV_PROJECT="$PWD" IC_TEMPERATURE=0 \
  "$fixture/Navigation Fixture.app/Contents/MacOS/InterviewCopilot"
```

## Streaming e memória

| Pergunta sintética | Primeiro conteúdo visível | Geração ponta a ponta |
| --- | ---: | ---: |
| Índices de banco de dados | 0,46 s | 15,49 s |
| Sincronização móvel | 11,51 s | 30,90 s |
| Testes unitários e de integração | 9,74 s | 15,05 s |

Os tempos vêm das métricas do backend nessa execução. A seleção durante streaming não espera a conclusão nem entra no caminho de geração. O app aplica cada delta ao objeto da geração em tempo constante para localização por ID. A resposta anterior permanece estável e, ao mudar de seleção, o painel lê a resposta já acumulada. A serialização do Inspector corre fora do caminho de geração e entrega fragmentos após o desfecho.

O pico de memória residente do processo SwiftUI foi de 130,7 MiB com captura pronta e chegou a 158,3 MiB até o fim da sessão. A diferença de 27,6 MiB inclui renderização, caches e diagnósticos. É uma amostra de uma execução, sem medição comparativa de latência nem atribuição de memória exclusivamente à navegação. O buffer guarda uma resposta por geração, reutiliza o texto no checkpoint e mantém referências às fontes e aos diagnósticos por geração.

## Testes

**298 testes aprovados**, incluindo a integração Swift App com áudio de sistema e o modelo local.

| Suíte | Aprovados |
| --- | ---: |
| Python | 246 |
| Swift App | 46 |
| Swift Capture | 6 |

```sh
.venv/bin/python -m unittest discover -s tests
env IC_MACOS_LIVE_VALIDATION=1 IC_TEMPERATURE=0 swift test --disable-sandbox --package-path macos-app
swift test --disable-sandbox --package-path swift-capture
```

As regressões cobrem duas gerações na mesma pergunta, revisões, streaming e navegação simultâneos, eventos duplicados e atrasados, cancelamento e falha, retorno ao Live mais recente, reinício, histórico com e sem SQLite e o Inspector por geração, inclusive com fragmentos atrasados. A suíte também exercita o replay de eventos v1 sem os novos campos.

Na primeira passada completa do Swift App ocorreu uma falha de inspeção de bytes no teste de exclusão do histórico. A instrumentação temporária confirmou uma divisão do marcador fictício da resposta após 8 bytes, com o restante na página de overflow apontada pelo registro. O teste agora usa marcadores adjacentes nos campos longos, de modo que a pré-condição encontra uma cópia inteira mesmo com a divisão. As verificações de integridade e de ausência de resíduos após a exclusão continuam aplicadas. O erro transitório `.unavailable` de recuperação relatado na avaliação Local Model Comparison tem outro sintoma. Os testes de exclusão e recuperação do histórico passaram juntos em 20 processos de teste consecutivos após o ajuste.

## Arquivos alterados

| Área | Arquivos |
| --- | --- |
| Eventos Live | `src/interview_copilot/live.py`, `src/interview_copilot/live_protocol.py`, `docs/live-json-protocol.md` |
| Estado Swift | `macos-app/Sources/InterviewCopilotCore/Models/LiveQuestion.swift`, `macos-app/Sources/InterviewCopilotCore/Models/BackendProtocol.swift`, `macos-app/Sources/InterviewCopilotCore/ViewModels/SessionViewModel.swift` |
| Arquivo SQLite | `macos-app/Sources/InterviewCopilotCore/Services/SessionHistoryRecorder.swift`, `macos-app/Sources/InterviewCopilotCore/Services/SessionHistoryStore.swift` |
| Interface | `macos-app/Sources/InterviewCopilot/Views/PracticeView.swift`, `macos-app/Sources/InterviewCopilot/Views/AnswerInspectorView.swift` |
| Testes | `tests/test_live_protocol.py`, `macos-app/Tests/InterviewCopilotCoreTests/SessionTests.swift`, `macos-app/Tests/InterviewCopilotCoreTests/HistoryTests.swift` |
| Avaliação | `evaluation/live-navigation/REPORT.md`, `evaluation/live-navigation/NavigationHarness.swift`, `evaluation/live-navigation/build-fixture.sh`, `evaluation/live-navigation/window-validation.jsonl` |

## Limitações

A memória do buffer aumenta com a quantidade de perguntas e gerações na sessão. Sessões longas e uso repetido do Inspector podem elevar o consumo por manter relatórios opt-in de até 1 MiB por geração. A janela real foi validada em uma sessão curta com três pedidos manuais. Detecção automática, substituição de pendências, cancelamentos, falhas e compatibilidade com eventos legados têm cobertura nos testes automatizados. Regeneração, tradução e Mini Window ficam fora desta etapa.
