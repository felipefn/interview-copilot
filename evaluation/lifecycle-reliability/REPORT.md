# Application Lifecycle & Failure Recovery

## Ambiente e escopo

10 de dezembro de 2026, macOS 26.7.3 (25G342), Apple Silicon. A avaliação usa o SwiftUI de produção em um bundle assinado de teste, o backend Python, o Core Audio, o SpeechAnalyzer e o Qwen3.5 9B MLX em LM Studio local. O perfil é AI, com RAG e estilo Natural, acionamento manual, temperatura 0, fonte System Audio e frases sintéticas do macOS reproduzidas como áudio. O histórico é habilitado apenas no diretório descartável de cada cenário. A automação aciona a janela real e o atalho registrado no menu AppKit.

A revisão partiu dos relatórios de [estabilidade](../stability/REPORT.md), [confiabilidade da transcrição](../transcription-reliability/REPORT.md) e [reprodução controlada](../controlled-transcription/REPORT.md). Os hashes da sessão original e dos artefatos verificados pela matriz anterior continuam válidos. A última matriz transcreveu 60/60 clipes e a investigação da perda intermitente ficou encerrada nesta etapa.

## Problemas e correções

### Encerramento no loop modal do AppKit

Na primeira execução, fechar a última janela durante streaming terminou o app em condições normais. Com o atalho Command+Q durante streaming ou escuta, AppKit executou a ação Quit e permaneceu esperando até o limite de 165 s de cada teste. O histórico dos dois casos ainda marcava a sessão como ativa. No cenário de streaming, armazenava uma resposta concluída e outra ainda em `streaming`. Após o encerramento forçado do bundle de teste, o Python permaneceu presente até a limpeza do executor. A amostra da thread principal mostra `performKeyEquivalent` → `terminate:` → `_shouldTerminate` → processamento de eventos em loop aninhado. O delegate retornava `terminateLater`, que abre o loop modal documentado pelo AppKit, e esperava uma `Task` da fila principal para encerrar a sessão. [Amostra de pilha](runs/baseline/command-q-main-thread.txt) · [Quit durante streaming](runs/app-validation/quit-generating/result.json) · [Quit durante escuta](runs/app-validation/quit-listening/result.json) · [AppKit](https://developer.apple.com/documentation/appkit/nsapplication/terminatereply/terminatelater)

O delegate mantém o loop principal disponível, solicita a parada da sessão, aguarda a conclusão da limpeza e do histórico e então pede o encerramento do app. Pedidos repetidos durante a parada compartilham a mesma operação. Fechar a última janela termina o app após a limpeza. Parar uma sessão mantém a janela disponível para uma nova sessão.

### Encerramento do backend e pipes herdados

O cliente podia ficar aguardando se o Python fechasse stdout e permanecesse vivo, ou se um descendente mantivesse os descritores abertos após a saída do Python. O cliente agora detecta o encerramento prematuro do fluxo de eventos, conclui a tentativa de encerramento do processo e limita a espera pela drenagem após a saída. A limpeza de descendentes mantém a verificação de PID e identidade de início. O histórico mantém respostas concluídas e encerra como interrompida a geração cujo backend desapareceu.

### Erros de geração e recuperação

As duas APIs de geração agora distinguem indisponibilidade, timeouts, SSE interrompido, resposta inválida, erro HTTP e indisponibilidade do modelo quando a resposta identifica o problema. No JSON Lines v1, a falha durante uma geração tem `fatal: false`, permite a transcrição contínua e libera a próxima solicitação manual. O cliente não reemite uma geração interrompida. Cancelamento voluntário continua no evento `answer.cancelled`; falha fatal de fonte de áudio mantém seu código específico e não muda a fonte selecionada. A interface separa a mensagem das informações técnicas e o backend registra apenas códigos, fase e status HTTP nas falhas LM Studio. Os corpos de erro de upstream e `stderr` bruto ficam fora das mensagens exibidas. [Protocolo JSON Lines](../../docs/live-json-protocol.md)

## Resultados

### Aplicação SwiftUI, áudio e inferência reais

| Cenário | Resultado | Estado verificado no histórico |
|---|---|---|
| Fechar a última janela durante streaming | O app saiu após a limpeza em 254 ms | Resposta concluída preservada; geração ativa cancelada |
| Command+Q durante streaming | O app saiu após a limpeza em 237 ms | Resposta concluída preservada; geração ativa cancelada |
| Command+Q durante a escuta | O app saiu após a limpeza em 153 ms | Sessão concluída, sem gerações |
| Parar sessão e iniciar outra | A janela continuou aberta e a nova sessão transcreveu e respondeu | Duas sessões e duas respostas concluídas |
| Encerrar o Python durante streaming | A interface indicou saída do backend e aceitou uma nova sessão | Primeira sessão interrompida, resposta anterior preservada, nova sessão concluída |
| Encerrar relay descartável durante streaming | A captura continuou após `lm_stream_interrupted`; a solicitação seguinte concluiu na mesma sessão após restabelecer o relay | Resposta anterior preservada, solicitação interrompida marcada como falha, nova resposta concluída |

Os tempos de encerramento medem do acionamento até a limpeza confirmada no aplicativo. A automação observou os subprocessos antes e durante cada execução e comparou a identidade dos processos após a saída do app, antes de qualquer limpeza de contingência. Todos os cenários concluíram com código de saída 0, `PRAGMA integrity_check` igual a `ok` e nenhum descendente observado ainda ativo. A checagem final incluiu os dois relays descartáveis. A instância compartilhada do LM Studio preservou sua identidade. [Resultados, PIDs e marcadores](runs/app-validation-fixed/) · [Checagem final](runs/tests/final-process-check.json)

Uma consulta real com um identificador fictício recebeu HTTP 404 com `model_not_found` na API nativa, apresentado como `lm_model_unavailable`. Com a API OpenAI-compatible, o mesmo servidor respondeu com o Qwen 9B carregado e retornou sucesso. O diagnóstico de indisponibilidade depende da evidência retornada pela API. [Sondagem local](runs/tests/missing-model.json)

### Falhas simuladas e regressões automatizadas

Os testes com transporte simulado exercitam recusa de conexão, timeout de conexão, timeout de leitura, SSE sem evento terminal, JSON SSE inválido, tipo de resposta HTML, HTTP 500, modelo indisponível, endpoint inexistente e erro de geração no stream. Em cada caso, o teste exige uma falha recuperável sem vazamento do corpo de erro, nova transcrição, uma nova solicitação manual bem-sucedida e encerramento normal.

- Python, 200 aprovados. [Log](runs/tests/python.log)
- Swift Capture, 6 aprovados. [Log](runs/tests/swift-capture.log)
- Swift App, 32 aprovados com o opt-in `qwen9BPracticeWithSystemAudio`. O cenário transcreveu áudio real, cancelou uma resposta automática, concluiu a solicitação manual seguinte e verificou o histórico. Na geração concluída, o primeiro texto visível levou 760 ms e a latência ponta a ponta foi de 3,81 s. [Log](runs/tests/swift-app-live.log)

## Arquivos alterados

- `InterviewCopilotApp.swift`, `BackendProcessClient.swift` e `BackendLaunch.swift` para o encerramento do aplicativo e dos subprocessos.
- `SessionViewModel.swift` e `PracticeView.swift` para separar mensagens da interface e diagnósticos.
- `llm/client.py`, `llm/streaming.py`, `live.py` e `docs/live-json-protocol.md` para classificar e documentar os erros e a recuperação.
- `ProcessTests.swift` e `test_live_protocol.py` para as regressões. `AppLifecycleHarness.swift`, `build-fixture.sh` e `run-app.py` reproduzem os cenários da janela real. Os resultados brutos ficaram em `evaluation/lifecycle-reliability/runs/`.

## Limitações e reprodução

O encerramento do processo real do LM Studio permanece pendente. O servidor desktop em uso pertence ao ambiente do usuário e este Mac não tinha um daemon de teste independente instalado e em execução. O cenário com relay encerra apenas o transporte descartável do teste. O processo LM Studio que executou a inferência continua em execução. A descoberta de processos verifica os descendentes observados, além da identidade do PID no momento de revalidar. A cobertura de áudio desta fase é System Audio.

Para repetir a automação com o modelo já carregado no servidor local, execute a partir da raiz do projeto. Informe um diretório de saída ainda inexistente. O bundle de teste usa arquivos de histórico separados e reproduz áudio sintetizado para validação.

```bash
swift build --package-path swift-capture
sh evaluation/lifecycle-reliability/build-fixture.sh
.venv/bin/python evaluation/lifecycle-reliability/run-app.py \
  evaluation/lifecycle-reliability/runs/repeticao-01
IC_MACOS_LIVE_VALIDATION=1 IC_TEMPERATURE=0 swift test --package-path macos-app
```

Para validar a queda real do servidor, use uma conta ou máquina de teste com uma instalação isolada do LM Studio. Carregue o Qwen3.5 9B MLX e inicie o servidor local daquela instância, por exemplo com `lms server start --bind 127.0.0.1 --port 1235`. No app, selecione `http://127.0.0.1:1235/v1` e inicie a prática. Aguarde o primeiro trecho de resposta, encerre somente o servidor identificado da instância de teste e confirme que novas transcrições continuam chegando. Reinicie o servidor, recarregue o mesmo modelo se necessário e solicite uma resposta manual no mesmo app. Verifique a falha da geração antiga e a conclusão da nova no histórico. [Servidor local](https://lmstudio.ai/docs/cli/serve/server-start) · [Instalação headless](https://lmstudio.ai/docs/developer/core/headless)
