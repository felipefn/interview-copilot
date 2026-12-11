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
- Na seção **Audio source**, escolha **System Audio** ou um aplicativo
  antes de iniciar. A lista mostra clientes Core Audio e indica aqueles
  com saída ativa. Reproduza áudio e clique em **Refresh audio sources**
  se um aplicativo recém-aberto ainda estiver ausente. As opções ficam
  desabilitadas enquanto a sessão está ativa. A fonte em uso aparece
  junto ao status na área principal. [Seleção de fonte](../docs/application-audio.md)
- As fontes técnicas mostram os chunks recuperados e quais entraram no
  prompt. O app mantém transcrição, perguntas e sugestões em memória
  durante a execução.

## Preferências e diagnóstico

O app restaura as preferências da última execução pelo `UserDefaults`,
incluindo a origem de áudio, estilo de resposta, tamanho do texto e
referências locais ao perfil profissional e à descrição da vaga. Para
configurar a detecção, use **Silence (ms)** na seção **Practice setup**.
**Normalize technical terms** controla a normalização com ou sem detecção
automática.

O app salva somente os caminhos dos arquivos de contexto. Quando a
autenticação do LM Studio estiver habilitada, forneça
`IC_LMSTUDIO_API_KEY` no ambiente do processo. O modo demo vale durante
a execução atual. **Restore Defaults**, no fim da sidebar, restaura a
configuração inicial após confirmação.

Antes de iniciar uma sessão, use **Check Backend** na seção **Local backend**.
O app testa o inicializador Python ou uv, valida os arquivos do projeto e
o contexto profissional selecionado, e usa o Swift Capture para descobrir a
fonte de áudio atual. Os resultados distinguem itens obrigatórios, opcionais
e não aplicáveis. O modelo de embeddings é verificado quando a estratégia de
retrieval o usa. BM25 e sessões com retrieval técnico desativado dispensam
essa consulta.

A API nativa distingue modelos carregados de modelos baixados. A API
OpenAI-compatible informa a presença no catálogo, que pode listar modelos
ainda não carregados. A consulta é local e somente de leitura. As rotas de
geração e embeddings, a abertura do tap de áudio e as permissões de gravação
são verificadas ao usar esses recursos em uma sessão autorizada.
[API nativa](https://lmstudio.ai/docs/developer/rest/list) ·
[API OpenAI-compatible](https://lmstudio.ai/docs/developer/openai-compat/models)

### Answer Inspector

Expanda **Answer Inspector**, abaixo da sugestão, e confirme **Collect
detailed diagnostics** antes de iniciar uma prática local. O diagnóstico da
última geração aparece após o desfecho, inclusive se ela for cancelada.
Uma nova geração substitui o diagnóstico anterior. A opção começa desligada
em cada execução do app e os dados ficam fora do histórico SQLite.

Use **Export JSON…** para salvar uma cópia após ler o aviso de privacidade.
O arquivo pode conter perguntas, contexto profissional e prompts. O CLI
`rag answer --inspect-json` exporta os mesmos grupos de dados para o fluxo
standalone. [Schema, exemplos e avaliação](../evaluation/answer-inspector/REPORT.md)

## Componentes e testes

Para arquivar uma sessão, habilite **Save local session history** em
**Privacy** antes de iniciar. Abra **History** após encerrar para consultar,
avaliar ou exportar respostas. [Histórico local e formatos de exportação](../docs/local-session-history.md)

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
métricas, fontes, encerramento e a gravação em um histórico temporário.
Exige o servidor local e acesso de áudio.

```bash
IC_MACOS_LIVE_VALIDATION=1 swift test --package-path macos-app --filter qwen9BPracticeWithSystemAudio
```
