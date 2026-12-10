# Interview Copilot para macOS

Aplicativo SwiftUI para simulações de entrevistas e usos autorizados no macOS
26 ou posterior. O app usa o [protocolo Live JSON Lines v1](../docs/live-json-protocol.md)
para executar a captura, o retrieval e a geração no backend Python local.

## Compilar e abrir

Na raiz do repositório, com Xcode 26 ou posterior, Swift 6.2 ou posterior e
`uv` instalado:

```bash
uv sync
swift build --package-path swift-capture
swift build --package-path macos-app
./macos-app/Scripts/build-app.sh
open "macos-app/.build/Interview Copilot.app"
```

O script produz um bundle local com assinatura ad hoc. Para abrir no Xcode:

```bash
open -a Xcode macos-app/Package.swift
```

No Xcode, selecione o esquema **InterviewCopilot**, o destino **My Mac** e
pressione Cmd+R. A versão empacotada acima pode ser aberta pelo Finder. Quando
as Command Line Tools forem a instalação ativa, selecione o Xcode para executar
os testes com `export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer`.

## Prática

- Para experimentar sem áudio ou LM Studio, ative **Demo backend** e clique
  em **Start Practice Session**. O demo reproduz uma parcial, revisa o segmento
  e faz streaming de uma sugestão fictícia. O bundle também pode ser aberto
  com `open "macos-app/.build/Interview Copilot.app" --args --demo`.
- Para usar áudio real, inicie o servidor local do LM Studio e disponibilize
  `qwen3.5-9b-mlx` ou `qwen/qwen3.8-27b`. Para Qwen 9B na API nativa, mantenha
  o [chat template local com thinking desligado](../README.md#qwen35-9b-mlx-no-lm-studio-04302).
- A pasta do projeto é procurada a partir do bundle e em
  `~/Developer/interview-copilot`. Também pode ser selecionada na sidebar.
  O app usa `.venv/bin/python` quando disponível. Como alternativa, procura
  `uv` nos diretórios usuais do Homebrew e do usuário ou aceita o caminho
  escolhido na interface. O backend é iniciado na raiz do projeto.
- Com a sessão em **Listening**, reproduza uma pergunta em inglês no áudio
  do sistema. Use **Request** ou Cmd+Enter, ou ative previamente a detecção
  automática. Cancele a resposta pelo botão de parada ao lado de **Request**.
  **Stop Practice Session** encerra o backend e a captura.
- Selecione **Natural**, **Talking Points** ou **Detailed** antes de iniciar.
  Com detecção automática, a pergunta mais recente fica pendente durante
  uma geração, com aviso quando substitui outra. Ela começa quando a
  geração atual libera o backend.
- Se o macOS solicitar acesso de áudio, use **System Settings → Privacy &
  Security → Screen & System Audio Recording**. Conceda acesso ao aplicativo
  ou ao processo que o macOS indicar e reinicie a sessão.
- A captura é do áudio do sistema. As fontes técnicas mostram os chunks
  recuperados e quais entraram no prompt. O app mantém transcrição, perguntas
  e sugestões em memória durante a execução.

## Componentes e testes

`InterviewCopilotCore` reúne os modelos Codable, a leitura de JSON Lines, os
clientes de processo e demonstração e o `SessionViewModel` observável.
`InterviewCopilot` contém a cena e as views SwiftUI. A sessão usa uma instância
de backend por vez. Sair pelo menu ou fechar a última janela aguarda o
encerramento, com escalonamento de sinais quando o backend não responde.

```bash
swift test --package-path macos-app
uv run python -m unittest discover -s tests
```

O teste opt-in abaixo reproduz uma frase sintética no Mac, usa o cliente Swift
real com o Qwen 9B, cancela a sugestão automática, solicita outra e verifica
métricas, fontes e encerramento. Exige o servidor local e acesso de áudio.

```bash
IC_MACOS_LIVE_VALIDATION=1 swift test --package-path macos-app --filter qwen9BPracticeWithSystemAudio
```
