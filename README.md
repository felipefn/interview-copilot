# Interview Copilot

Aplicativo macOS (em construção) para entrevistas de emprego em inglês:
captura o áudio da entrevista, transcreve as perguntas e mostra **sugestões
curtas de resposta em inglês simples (A2-B1)**, geradas 100% localmente.

## Etapas

| Etapa | Escopo | Status |
|-------|--------|--------|
| 1 | Núcleo de geração de respostas (terminal → LM Studio/Qwen, streaming) | ✅ atual |
| 2 | Captura, transcrição local com SpeechAnalyzer e sugestões sob demanda | 🚧 MVP `live` no CLI |
| 3 | Interface gráfica macOS | ⏳ planejada |

A geração de respostas roda no **LM Studio** local (http://127.0.0.1:1234/v1).
A transcrição roda no Mac com os modelos de fala do macOS.

## Como executar (etapa 1)

Pré-requisitos:

1. [LM Studio](https://lmstudio.ai) em execução, com o servidor local
   habilitado (**Settings → Server**) e o modelo `qwen/qwen3.8-27b` carregado.
2. Python 3.12 + [uv](https://docs.astral.sh/uv/) (o ambiente `.venv` já está
   pronto neste projeto).

```bash
uv run interview-copilot
```

(também funciona: `uv run python -m interview_copilot`)

Depois de digitar a pergunta, a sugestão vai aparecendo na tela **em
streaming**, frase a frase. `quit` (ou Ctrl+C / Ctrl+D) sai do programa.

## Configuração do modelo

Na raiz do projeto, ajuste os valores em `pyproject.toml`:

```toml
[tool.interview-copilot]
model = "qwen/qwen3.8-27b"
temperature = 0.4
max_tokens = 192
```

As variáveis de ambiente continuam disponíveis e têm precedência.

| Variável | Padrão | Descrição |
|---|---|---|
| `IC_LMSTUDIO_BASE_URL` | `http://127.0.0.1:1234/v1` | URL do servidor LM Studio |
| `IC_LMSTUDIO_MODEL` | `qwen/qwen3.8-27b` | Modelo carregado no LM Studio |
| `IC_LMSTUDIO_API_KEY` | `lm-studio` | Ignorado pelo LM Studio local |
| `IC_TEMPERATURE` | `0.4` | Temperatura de amostragem |
| `IC_MAX_TOKENS` | `192` | Limite de tokens por geração |
| `IC_TIMEOUT_CONNECT` | `5.0` | Tempo máx. (s) para abrir a conexão |
| `IC_TIMEOUT_READ` | `120.0` | Tempo máx. (s) de silêncio entre tokens |
| `IC_MAX_RETRIES` | `1` | Tentativas extras de conexão |
| `IC_DISABLE_THINKING` | `1` | Envia `reasoning: "off"`. Com `0`, usa o padrão do modelo no servidor |

Exemplo com outro modelo:

```bash
IC_LMSTUDIO_MODEL=qwen/qwen3.5-32b uv run interview-copilot
```

## Medir a latência do LM Studio

Com o servidor local do LM Studio em execução, rode:

```bash
uv run interview-copilot benchmark
```

O benchmark usa a mesma API e configuração que o modo `live`. Ele reutiliza
uma instância carregada do modelo ou carrega uma vez antes de medir. Em seguida,
envia cinco perguntas fixas e imprime os tempos de cada execução e suas medianas.
O modelo permanece residente entre as requisições. O benchmark dispensa captura
de áudio e Swift.

Cada tempo é acumulado desde o início da requisição: headers HTTP, primeiro
evento SSE completo, primeiro fragmento de reasoning, primeiro conteúdo visível
e evento final `chat.end`. `n/a` indica que a etapa não foi observada. As medianas
exibem a quantidade de amostras disponíveis. Quando o servidor informa a
contagem de tokens de reasoning, ela também aparece no relatório.

No LM Studio 0.4.30, o CLI usa `POST /api/v1/chat` com `reasoning: "off"` para
pedir a desativação do thinking no Qwen. Os eventos `reasoning.delta` entram
apenas na medição, e o texto visível é exibido conforme chega. Para comparar
com a configuração padrão do modelo, rode `IC_DISABLE_THINKING=0 uv run
interview-copilot benchmark`. [API de chat do LM Studio](https://lmstudio.ai/docs/developer/rest/chat)

## Estrutura do código

```
src/interview_copilot/
├── main.py              # REPL: lê perguntas, imprime sugestões em streaming
├── config.py            # Settings (env vars → dataclass imutável)
├── llm/
│   ├── client.py        # Cliente OpenAI (LM Studio) + erros amigáveis
│   └── prompts.py       # System prompt: inglês A2-B1, 2–4 frases, sem fatos inventados
├── sources/
│   ├── base.py          # Protocolo QuestionSource (ponto de extensão)
│   └── terminal.py      # Fonte atual: teclado
├── audio/               # (etapa 2) AudioData + protocolo AudioCapture
└── transcription/       # (etapa 2) protocolo Transcriber + placeholder Whisper
```

**Decisões de arquitetura**

- O REPL depende apenas do protocolo `QuestionSource` e do `LLMClient`.
  O CLI Swift de áudio roda separadamente.
- Os erros do SDK `openai` são traduzidos para `LLMError`/`LLMConnectionError`/
  `LLMTimeoutError`/`LLMHttpError`, com mensagens e dicas acionáveis
  ("inicie o LM Studio", "carregue o modelo", etc.).
- Timeouts por componente (conexão ~5 s, leitura = silêncio máximo entre
  tokens ~120 s) — uma resposta longa não é erro; um servidor morto é.
- O prompt proíbe explicitamente inventar empregos, empresas, projetos e
  números: as respostas são **gerais e neutras**, para o candidato adaptar à
  sua experiência real.

## Validar a captura de áudio no macOS

Em macOS 14.2 ou posterior, monitore o áudio de saída do sistema com Core Audio
Process Taps e HAL Audio Unit. Autorize a gravação de áudio do sistema quando
o macOS solicitar.

```bash
swift run --package-path swift-capture swift-capture capture-system
```

Reproduza áudio em um aplicativo. O som continua na saída normal, e o CLI mostra
`buffers`, `samples`, `rms`, `peak` e `format` a cada segundo. Pressione Ctrl+C
para encerrar e ver o total de buffers e amostras.

Para monitorar um único aplicativo via ScreenCaptureKit, autorize a gravação de
tela e áudio do sistema para o terminal nas configurações de privacidade do macOS
e reinicie o terminal.

```bash
swift run --package-path swift-capture swift-capture list-apps
swift run --package-path swift-capture swift-capture capture <bundleID>
```

Substitua `<bundleID>` pelo identificador listado e reproduza áudio no aplicativo.
Durante a reprodução, espere `samples` acima de zero e atividade em `rms` e
`peak`. `rms=n/a` indica que nenhuma amostra pôde ser medida naquele segundo.
Use Ctrl+C para encerrar. A ferramenta exibe métricas no terminal, sem gravar
arquivos nem capturar o microfone.

## Transcrever áudio do sistema em tempo real

Use macOS 26 ou posterior em um Mac compatível com `SpeechTranscriber`.
Compile com o SDK do macOS 26 ou posterior. Se o modelo do idioma ainda não
estiver instalado, o macOS baixa os recursos via `AssetInventory` antes de
iniciar a captura. A transcrição ocorre no dispositivo.

```bash
swift run --package-path swift-capture swift-capture transcribe-system --language en-US
```

Autorize a gravação de áudio do sistema se solicitado e reproduza uma fala em
inglês. O CLI exibe hipóteses como `[partial]` e trechos consolidados como
`[final]`. Pressione Ctrl+C para interromper a captura e receber os resultados
finais pendentes.

Para conferir a comunicação Swift → Python, compile o executável e rode o modo
de visualização dos eventos a partir da raiz do projeto:

```bash
swift build --package-path swift-capture
uv run interview-copilot transcribe-system --language en-US
```

O Python usa `swift-capture/.build/debug/swift-capture` por padrão. Use
`--swift-binary /caminho/para/swift-capture` para escolher outro executável.
Cada linha exibida é um evento recebido. O texto de cada revisão substitui o
anterior no estado do segmento, e o modo de visualização opera separadamente
do REPL de respostas.

O Swift também aceita `transcribe-system --language en-US --json` diretamente.
Nesse modo, `stdout` entrega um objeto JSON por linha em UTF-8. `type` é
`partial` ou `final`, `segment_id` identifica o trecho na sessão, `text` contém
a revisão completa e `timestamp_ms` marca o início do trecho no áudio. Os
diagnósticos saem em `stderr`.

`SystemAudioTap.swift` e `SystemTranscription.swift` foram adaptados do
[Cicada](https://github.com/wquguru/cicada), de wquguru e colaboradores, sob a
[licença Apache 2.0](LICENSES/Apache-2.0.txt).
Inclua uma cópia da licença ao redistribuir o código adaptado ou o binário.

## Receber sugestões durante a transcrição

No macOS 26 ou posterior, inicie o servidor local do LM Studio e carregue o
modelo configurado. A partir da raiz do projeto, compile o CLI Swift e execute:

```bash
swift build --package-path swift-capture
uv run interview-copilot live --language en-US
```

Reproduza uma pergunta em inglês. O CLI mostra as transcrições finais. Pressione
Enter em uma linha vazia para pedir uma resposta curta à pergunta mais recente.
Cada pedido usa até 60 segundos de contexto, incluindo a hipótese parcial mais
recente quando ela acompanha a fala atual. O CLI continua recebendo áudio durante
a geração e ignora novos pedidos até a sugestão em andamento terminar.

`[suggestion]` mostra a resposta em streaming. `[timing]` mostra os tempos de
cada etapa da requisição. Pressione Ctrl+C para cancelar a geração em andamento
e encerrar a captura.

## Próximos passos

- Etapa 2: validar o fluxo `live` em uma conversa real.
- Etapa 3: interface macOS (por exemplo, SwiftUI) mostrando a pergunta
  transcrita e a sugestão.
