# Interview Copilot

Aplicativo macOS (em construção) para entrevistas de emprego em inglês:
captura o áudio da entrevista, transcreve as perguntas e mostra **sugestões
curtas de resposta em inglês simples (A2-B1)**, geradas 100% localmente.

## Etapas

| Etapa | Escopo | Status |
|-------|--------|--------|
| 1 | Núcleo de geração de respostas (terminal → LM Studio/Qwen, streaming) | ✅ atual |
| 2 | Captura de microfone + transcrição com Whisper (local) | ⏳ planejada |
| 3 | Interface gráfica macOS | ⏳ planejada |

Nenhuma etapa usa serviços pagos ou nuvem: todo o processamento roda no seu
Mac via **LM Studio** (http://127.0.0.1:1234/v1).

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

> ⚠️ **Latência:** o modelo Qwen3.8 "pensa" antes de responder. Já enviamos
> `enable_thinking: false` para minimizar isso, mas espere ~15–25 s por
> sugestão. Para respostas mais rápidas, desligue o "thinking" na própria
> tela de configurações do modelo no LM Studio.

## Configuração (variáveis de ambiente)

Todos os padrões funcionam com o setup padrão do LM Studio; nada precisa ser
configurado para usar.

| Variável | Padrão | Descrição |
|---|---|---|
| `IC_LMSTUDIO_BASE_URL` | `http://127.0.0.1:1234/v1` | URL do servidor OpenAI-compatible |
| `IC_LMSTUDIO_MODEL` | `qwen/qwen3.8-27b` | Modelo carregado no LM Studio |
| `IC_LMSTUDIO_API_KEY` | `lm-studio` | Ignorado pelo LM Studio local |
| `IC_TEMPERATURE` | `0.4` | Temperatura de amostragem |
| `IC_MAX_TOKENS` | `1024` | Máx. de tokens (precisa ser folgado: o "thinking" do Qwen consome parte do orçamento) |
| `IC_TIMEOUT_CONNECT` | `5.0` | Tempo máx. (s) para abrir a conexão |
| `IC_TIMEOUT_READ` | `120.0` | Tempo máx. (s) de silêncio entre tokens |
| `IC_MAX_RETRIES` | `1` | Tentativas extras em falhas de transporte |
| `IC_DISABLE_THINKING` | `1` | Pede ao Qwen para pular a fase de "pensamento" |

Exemplo com outro modelo:

```bash
IC_LMSTUDIO_MODEL=qwen/qwen3.5-32b uv run interview-copilot
```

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

- O REPL depende apenas do protocolo `QuestionSource` e do `LLMClient` —
  na etapa 2, uma fonte `microfone → Whisper` entra no lugar do teclado sem
  tocar no resto do pipeline.
- Os erros do SDK `openai` são traduzidos para `LLMError`/`LLMConnectionError`/
  `LLMTimeoutError`/`LLMHttpError`, com mensagens e dicas acionáveis
  ("inicie o LM Studio", "carregue o modelo", etc.).
- Timeouts por componente (conexão ~5 s, leitura = silêncio máximo entre
  tokens ~120 s) — uma resposta longa não é erro; um servidor morto é.
- O prompt proíbe explicitamente inventar empregos, empresas, projetos e
  números: as respostas são **gerais e neutras**, para o candidato adaptar à
  sua experiência real.

## Próximos passos (fora do escopo desta etapa)

- Etapa 2: `sounddevice`/CoreAudio para captura + `faster-whisper` local
  (detecção de fim de fala; a estrutura `audio/` + `transcription/` já está
  pronta).
- Etapa 3: interface macOS (por exemplo, SwiftUI) mostrando a pergunta
  transcrita e a sugestão.
