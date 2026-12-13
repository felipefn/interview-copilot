# Interview Copilot

Aplicativo macOS (em construção) para entrevistas de emprego em inglês:
captura o áudio da entrevista, transcreve as perguntas e mostra **sugestões
de resposta em inglês profissional (C1)**, geradas 100% localmente.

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
max_tokens = 384
```

As variáveis de ambiente continuam disponíveis e têm precedência.

| Variável | Padrão | Descrição |
|---|---|---|
| `IC_LMSTUDIO_BASE_URL` | `http://127.0.0.1:1234/v1` | URL do servidor LM Studio |
| `IC_LMSTUDIO_MODEL` | `qwen/qwen3.8-27b` | Modelo carregado no LM Studio |
| `IC_LMSTUDIO_API_KEY` | `lm-studio` | Ignorado pelo LM Studio local |
| `IC_TEMPERATURE` | `0.4` | Temperatura de amostragem |
| `IC_MAX_TOKENS` | `384` | Limite de tokens por geração |
| `IC_TIMEOUT_CONNECT` | `5.0` | Tempo máx. (s) para abrir a conexão |
| `IC_TIMEOUT_READ` | `120.0` | Tempo máx. (s) de silêncio entre tokens |
| `IC_MAX_RETRIES` | `1` | Tentativas extras de conexão |
| `IC_LMSTUDIO_BACKEND` | `native` | `native` usa `/api/v1/chat` e `openai` usa `/v1/chat/completions` |
| `IC_DISABLE_THINKING` | `1` | Pede thinking desligado ao backend. Com `0`, usa o template e a configuração do modelo no servidor |
| `IC_EMBEDDING_MODEL` | `text-embedding-nomic-embed-text-v1.5` | Modelo de embeddings no LM Studio |
| `IC_EMBEDDING_BATCH_SIZE` | `16` | Número máximo de documentos por lote de embeddings |
| `IC_RAG_INDEX_PATH` | `.cache/rag/index.sqlite3` | Caminho do índice SQLite compartilhado pelos perfis |

Exemplo com outro modelo:

```bash
IC_LMSTUDIO_MODEL=qwen/qwen3.5-32b uv run interview-copilot
```

## Medir a latência do LM Studio

Com o servidor local do LM Studio em execução, rode:

```bash
uv run interview-copilot benchmark
```

Esse comando usa as cinco perguntas comportamentais. Para usar as cinco
perguntas técnicas sobre Flutter e Git, rode:

```bash
uv run interview-copilot benchmark --technical
```

O benchmark usa a mesma API e configuração que o modo `live`. Ele reutiliza
uma instância carregada do modelo ou carrega uma vez antes de medir. Em seguida,
envia cinco perguntas fixas e imprime os tempos de cada execução e suas medianas.
O modelo permanece residente entre as requisições. O benchmark dispensa captura
de áudio e Swift.

Cada tempo é acumulado desde o início da requisição: headers HTTP, primeiro
evento SSE completo, primeiro fragmento de reasoning, primeiro conteúdo visível
e evento final (`chat.end` no nativo, `[DONE]` no OpenAI-compatible). `n/a`
indica que a etapa não foi observada. As medianas
exibem a quantidade de amostras disponíveis. Quando o servidor informa a
contagem de tokens de reasoning, ela também aparece no relatório.

O backend nativo envia `reasoning: "off"` para modelos que expõem esse controle,
como o Qwen3.8-27B do catálogo. O raciocínio entra apenas na medição, e o texto
visível é exibido conforme chega. [API nativa](https://lmstudio.ai/docs/developer/rest/chat)

### Qwen3.5-9B-MLX no LM Studio 0.4.30+2

O template do 9B usa um bloco `<think>` já fechado quando `enable_thinking`
é `false`. O modelo instalado sem metadados de reasoning rejeita `reasoning:
"off"` na API nativa. O backend OpenAI-compatible permite testar o parâmetro
de template recomendado pela Qwen, que o LM Studio pode ignorar para essa
variante. [Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B#instruct-or-non-thinking-mode) · [Relato de compatibilidade](https://github.com/lmstudio-ai/lmstudio-bug-tracker/issues/1990)

```bash
IC_LMSTUDIO_BACKEND=openai IC_LMSTUDIO_MODEL=qwen3.5-9b-mlx \
  IC_DISABLE_THINKING=1 uv run interview-copilot benchmark
```

Para forçar o modo sem thinking no modelo, no LM Studio abra **My Models**
(⌘3), selecione o 9B e abra a engrenagem. Em **Prompt Template**, selecione
**Jinja** no template personalizado e acrescente esta linha no início do
template atual. Salve a alteração e recarregue o modelo. [Configuração do template no LM Studio](https://lmstudio.ai/docs/app/advanced/prompt-template)

```jinja
{%- set enable_thinking = false %}
```

Depois, rode com a API nativa e deixe o template do 9B controlar o thinking:

```bash
IC_LMSTUDIO_BACKEND=native IC_LMSTUDIO_MODEL=qwen3.5-9b-mlx \
  IC_DISABLE_THINKING=0 uv run interview-copilot benchmark
```

Confira se há conteúdo visível e se o primeiro reasoning aparece como `n/a`.
Quando o servidor disponibiliza a contagem, confira também se os tokens de
reasoning são zero. `lms log stream` permite inspecionar o prompt formatado no
servidor. [Chat Completions do LM Studio](https://lmstudio.ai/docs/developer/openai-compat/chat-completions)

## Estrutura do código

```
src/interview_copilot/
├── main.py              # REPL: lê perguntas, imprime sugestões em streaming
├── config.py            # Settings (env vars → dataclass imutável)
├── llm/
│   ├── client.py        # Cliente OpenAI (LM Studio) + erros amigáveis
│   └── prompts.py       # System prompt para respostas de nível sênior em inglês C1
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
- O prompt orienta respostas técnicas de 100 a 180 palavras e comportamentais
  de 60 a 100, ajustadas à pergunta. Ele usa os fatos fornecidos sobre o
  candidato e trata exemplos ilustrativos como hipotéticos.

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

No macOS 26 ou posterior, inicie o servidor local do LM Studio. A partir da raiz
do projeto, compile o CLI Swift e escolha o perfil da simulação.

```bash
swift build --package-path swift-capture
uv run interview-copilot live --language en-US --profile mobile
uv run interview-copilot live --language en-US --profile hybrid --strategy hybrid \
  --candidate professional/local/candidate.toml --job-description professional/local/vaga.txt --top-k 5
uv run interview-copilot live --language en-US --profile ai --no-rag
```

Reproduza uma pergunta em inglês e pressione Enter em uma linha vazia. A fala
mais recente, inclusive uma parcial, fornece a consulta principal. O histórico
de até 60 segundos esclarece o contexto. Para uma continuação curta como
“And how would you test it?”, a busca pode consultar também a fala anterior,
preservando a prioridade dos primeiros resultados da consulta principal.

O modelo, o tokenizer e os retrievers são preparados antes da captura e
reutilizados até o fim da sessão. O padrão é perfil `hybrid`, com BM25 para
`mobile` e `ai` e RRF para `hybrid`. O contexto técnico pode usar até 1.500
tokens e o profissional até 600, dentro da janela do modelo e com a reserva de
saída preservada. `--no-rag` pula a busca técnica. O contexto profissional fica
disponível quando `--candidate` é informado.

A captura continua durante o streaming. Digite `/cancel` e pressione Enter
para cancelar apenas a sugestão. Pressione Ctrl+C para encerrar também a
transcrição. Um pedido novo é aceito quando a geração anterior tiver terminado
ou liberado seus recursos após o cancelamento.

`[timing]` mostra separadamente retrieval técnico e profissional, construção
do contexto, primeiro conteúdo visível, geração total e ponta a ponta desde
o acionamento. O registro inclui o número de chunks recuperados e utilizados.

### Detectar perguntas em uma simulação

```bash
uv run interview-copilot live --profile mobile --language en-US --auto-question --question-silence-ms 850
uv run interview-copilot live --profile mobile --no-auto-question
```

O modo manual é o padrão. O detector experimental usa regras locais para
perguntas em inglês, acompanha revisões por segmento e aguarda texto final
antes de gerar. Sem ponto de interrogação, o detector pode confirmar um
enunciado completo após 850 ms sem revisão de texto ou na chegada de outra
fala independente. O intervalo usa a chegada dos eventos da transcrição
como referência. Pausas sozinhas nunca confirmam um enunciado incompleto.

O terminal registra a categoria e o motivo da detecção ou rejeição. A fala
original continua disponível em `[final]`. A pergunta enviada ao pipeline
pode reunir mais de um segmento, e a interpretação técnica continua sendo
registrada separadamente quando houver correções. Se houver uma sugestão em
andamento, a pergunta detectada mais recente fica pendente e inicia uma
nova geração assim que a atual termina ou é cancelada com `/cancel`.
O terminal informa se outra pergunta substitui a pendente. Para encerrar
a sessão, pressione Ctrl+C.

O modo live usa **Natural** como estilo padrão. Selecione **Talking Points**
para praticar com três a cinco pontos ou **Detailed** para estudar a resposta.
A seleção de evidências é feita antes de preencher o prompt e pode escolher
zero fontes. Perguntas compostas podem consultar as partes da pergunta
separadamente. [Avaliação comparativa](evaluation/adaptive/README.md)

```bash
uv run interview-copilot live --profile mobile --answer-style talking-points
```

Reproduza uma afirmação, uma pergunta e um follow-up em inglês no áudio do
sistema. Para reproduzir as métricas do dataset rotulado sem captura nem
modelo, execute:

```bash
uv run python tests/test_question_detection.py --report
```

### Controlar uma sessão por JSON Lines

`uv run interview-copilot live --json` habilita comandos por stdin e eventos
por stdout. O protocolo v1 cobre início e fim da sessão, transcrição,
detecção, geração, métricas e cancelamento. O formato dos comandos e uma
sessão de exemplo estão na [documentação do protocolo](docs/live-json-protocol.md).

### Aplicativo macOS

O [aplicativo SwiftUI](macos-app/README.md) usa o mesmo backend local e inclui
um modo de demonstração para experimentar a interface sem captura ou LM Studio.

### Interpretar termos técnicos na fala

O modo `live` usa os vocabulários TOML de `knowledge/vocabulary/`. O perfil
define os domínios permitidos. Um alias explícito pode fornecer a forma
canônica. Para erros de transcrição ambíguos, o CLI procura uma pista técnica
independente na fala atual ou nas duas falas anteriores, quando a pergunta
retoma o contexto. Pistas conflitantes e alternativas igualmente sustentadas
mantêm o original. O terminal mostra as versões original e interpretada e o
motivo de cada sugestão aplicada ou descartada. O retrieval usa a versão
interpretada com as correções sustentadas. O histórico mantém as falas
originais, com uma interpretação separada quando ajuda a explicar uma
pergunta complementar.

Para ajustar o vocabulário, use `--vocabulary-dir` com os arquivos
`mobile.toml`, `ai.toml` e `shared.toml`. Cada termo declara `canonical`,
`aliases`, `errors`, `cues` e `blockers`. Use `aliases` para variantes
inequívocas e `errors` para candidatos que exigem pistas. Campos opcionais
`contextual = false` e `canonical_case = false` controlam a normalização
do identificador canônico e a preservação da capitalização, respectivamente.
`--no-normalization` preserva a transcrição como consulta e desativa o
carregamento do vocabulário.

```bash
uv run interview-copilot understand "How does git re bass affect commits?" --profile mobile
uv run interview-copilot understand "What about cube it?" --profile mobile \
  --previous "The Flutter app uses state management."
uv run interview-copilot live --profile ai --no-normalization
```

`understand` funciona localmente, sem iniciar a captura ou o LM Studio, e
mostra o tempo da interpretação. As substituições usam variantes cadastradas
e pistas textuais, portanto grafias imprevistas podem passar sem correção.

## Preparar a base de conhecimento local

Os perfis em `knowledge/profiles/` definem o nível C1, as especialidades,
os diretórios permitidos e as instruções de resposta de cada vaga. Os comandos
`live` e `rag answer` usam as instruções do perfil escolhido.

| Perfil | Vaga | Bases permitidas em `knowledge/` |
|---|---|---|
| `mobile` | Senior Mobile Engineer | `technical/mobile`, `technical/shared`, `professional` |
| `ai` | Applied AI Engineer | `technical/ai`, `technical/shared`, `professional` |
| `hybrid` | Mobile & AI Software Engineer | `technical/mobile`, `technical/ai`, `technical/shared`, `professional` |

Na raiz do projeto, rode a ingestão para ver os totais por categoria:

```bash
uv run interview-copilot rag ingest
uv run interview-copilot rag ingest --profile mobile
uv run interview-copilot rag ingest --profile ai
uv run interview-copilot rag ingest --profile hybrid
uv run interview-copilot rag ingest --profile hybrid --chunk-size 900 --overlap 120
```

A ingestão lê arquivos `.md` e `.markdown` em UTF-8, inclusive em subpastas.
A opção sem perfil processa a união das bases uma vez. Cada chunk registra
todos os perfis compatíveis com o documento, mesmo quando a ingestão usa um
perfil específico. O CLI mostra as estatísticas e `ingest_knowledge` em
`interview_copilot.rag.ingestion` disponibiliza os registros em memória.

Tamanho e overlap são medidos em caracteres. Os padrões são 1.200 e 150,
respectivamente. Os chunks preservam as seções e mantêm inteiros os blocos de
código delimitados no nível do documento ou indentados, inclusive quando
ultrapassam o tamanho-alvo. Cada chunk
tem um ID determinístico, texto, caminho relativo a `knowledge/`, título,
seção, categoria, fonte, versão quando disponível e perfis compatíveis.

Para informar título, fonte e versão, adicione um cabeçalho TOML opcional
no início do arquivo Markdown:

```toml
+++
title = "Teste de integração no Flutter"
source = "Nota interna de engenharia"
version = "1.0"
+++
```

Por padrão, o título vem do primeiro H1 ou do nome do arquivo. O caminho
relativo identifica a fonte quando o cabeçalho não informa uma. A base
`professional` contém um modelo em branco para registrar experiências
confirmadas do candidato.

### Buscar na base com BM25

Rode na raiz do projeto:

```bash
uv run interview-copilot rag search "Flutter platform channel" --profile mobile --top-k 5
uv run interview-copilot rag search "retrieval grounding" --profile ai
uv run interview-copilot rag search "Git rebase" --profile hybrid
```

O índice usa título, seção e conteúdo de cada chunk. A tokenização ignora
diferenças de maiúsculas e preserva identificadores como `MethodChannel`,
`invokeMethod`, `bloc_concurrency` e `asyncio`. Componentes de identificadores
também são indexados para que `method channel` encontre `MethodChannel`. O BM25
calcula a frequência documental dos termos e o comprimento médio sobre os
chunks elegíveis para o perfil. Empates seguem a ordem por caminho e ID do chunk.

Sem `--profile`, a busca abrange toda a base. `--top-k` aceita um inteiro positivo
e tem padrão 5. O CLI mostra o número de chunks elegíveis, o score, os metadados
e o conteúdo de cada resultado. A latência mede a consulta depois da ingestão e
da construção do índice em memória.

`BM25Retriever` implementa a interface `Retriever` em
`interview_copilot.rag.retrieval` e retorna os chunks completos com seus scores.

### Buscar por similaridade semântica

Com o servidor local do LM Studio ativo e o modelo de embeddings disponível,
execute a partir da raiz do projeto:

```bash
uv run interview-copilot rag search "How do I handle concurrent asynchronous operations?" --profile mobile --strategy semantic --top-k 5
```

`--strategy bm25` seleciona a busca lexical e continua sendo o padrão. Na busca
semântica, o provider usa a URL e o token já configurados para o LM Studio, com
`POST /v1/embeddings`. Identificadores que contêm `nomic-embed` recebem os prefixos
`search_document:` e `search_query:`. Outros identificadores recebem o texto
diretamente. [API do LM Studio](https://lmstudio.ai/docs/developer/openai-compat/embeddings) · [Modelo Nomic](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5)

O índice gera os embeddings dos chunks em lotes e os armazena em SQLite. A
busca carrega e normaliza os vetores com NumPy, filtra os chunks pelo perfil e
calcula a similaridade de cosseno. Com o índice atualizado, apenas o vetor da
consulta é gerado. O CLI mede separadamente a preparação do índice, o embedding
da consulta, o cálculo da similaridade e a busca total após a preparação.

### Combinar busca lexical e semântica

```bash
uv run interview-copilot rag search "Flutter platform channel" --profile mobile --strategy hybrid --top-k 5
```

A busca híbrida filtra os dois rankings pelo perfil e usa Reciprocal Rank
Fusion (RRF). Cada ocorrência contribui com `peso / (k + posição)`, contando
posições a partir de 1. As contribuições são somadas pelo ID do chunk, e
empates seguem caminho e ID. `--rrf-k` tem padrão 60. Os pesos positivos
`--bm25-weight` e `--semantic-weight` têm padrão 1. `--candidates` tem padrão
20 por estratégia e sobe até `--top-k` quando necessário.

O relatório mostra os tempos de BM25, busca semântica, fusão e consulta total,
separados da construção do índice. Cada resultado indica seu score RRF e sua
posição e score originais em cada ranking em que apareceu.

Use `--fallback-bm25` para permitir busca lexical quando o serviço de embeddings
estiver indisponível. O relatório informa a causa e exibe o score BM25 nesse caso.

### Atualizar o índice SQLite

```bash
uv run interview-copilot rag index
uv run interview-copilot rag index --profile mobile
uv run interview-copilot rag index --status
uv run interview-copilot rag index --rebuild
```

O SQLite armazena metadados e vetores binários float32 em um arquivo compartilhado
por todos os perfis. As buscas semântica e híbrida sincronizam automaticamente
as categorias consultadas. Em atualizações incrementais, o índice reutiliza
vetores com o mesmo texto efetivo e configuração de embeddings. Alterações
apenas de fonte ou versão aparecem como chunks alterados com zero embeddings
gerados. Mudanças em título, seção ou corpo que afetem o texto enviado podem
gerar novos vetores.

`--profile` limita a atualização às categorias do perfil. `--rebuild` regenera
os vetores do escopo selecionado. Com `--status`, o CLI mostra a quantidade de
documentos, chunks e embeddings, os modelos armazenados e o tamanho do banco
sem conectar ao LM Studio. Se uma atualização falhar, a transação preserva os
dados anteriormente indexados.

### Avaliar a recuperação

```bash
uv run interview-copilot rag evaluate --profile mobile --strategy all --top-k 5
uv run interview-copilot rag evaluate --profile ai --strategy all --top-k 1 3 5
uv run interview-copilot rag evaluate --profile hybrid --strategy all --split final --top-k 5 --output evaluation-hybrid.json
```

O [dataset de referência](evaluation/retrieval_golden.jsonl) contém 15 perguntas
por perfil. Use `dev` para investigar mudanças e `final` para avaliar uma
configuração já escolhida. O padrão é `dev`, com 10 perguntas por perfil.
`--split all` combina as partições e deve ser usado só depois de fixar a
configuração. As cinco perguntas finais por perfil ficam reservadas para
avaliação. Cada partição inclui uma pergunta sem cobertura suficiente.

As referências foram anotadas manualmente por caminho e seção, com grau 2
para evidência direta e grau 1 para apoio. As métricas de qualidade são médias
por pergunta coberta. Cada seção recebe crédito na primeira ocorrência. Chunks
repetidos da mesma seção ocupam posições no ranking. Precision@K usa K no
denominador, Recall@K usa o total de seções anotadas, MRR@K considera a
primeira ocorrência relevante até K, e nDCG@K usa ganho `2^grau − 1`.
Perguntas sem cobertura têm uma contagem separada de resultados retornados.

O comando usa o mesmo corpus e o mesmo corte máximo para as estratégias
selecionadas. O tempo de consulta inclui o embedding da pergunta em semantic
e hybrid. A preparação do índice compartilhado, a consulta de aquecimento e
a exportação ficam fora das latências média, P50 e P95. Com `--strategy bm25`,
a avaliação roda localmente sem servidor de embeddings. O JSON reúne as
métricas agregadas e os chunks retornados por pergunta.

### Gerar uma resposta com evidências recuperadas

```bash
uv run interview-copilot rag answer "How would you resume a Flutter stream after reconnecting?" --profile mobile --strategy bm25 --top-k 5
uv run interview-copilot rag answer "How would you resume a Flutter stream after reconnecting?" --profile mobile --no-rag
uv run interview-copilot rag answer "How would you resume a Flutter stream after reconnecting?" --profile mobile --context-budget 1000 --output-json answer.json
```

`mobile` e `ai` usam BM25 por padrão. O padrão de `hybrid` é RRF.
`--strategy bm25|semantic|hybrid` altera a estratégia para a execução. As
estratégias que usam embeddings reutilizam o SQLite e recorrem ao BM25 com um
diagnóstico se o índice ou o provider estiver indisponível. Com `--no-rag`, o
comando mantém o perfil e as configurações de geração e pula a recuperação.

`--context-budget` limita o bloco de evidências a 2.000 tokens por padrão.
O SDK do LM Studio conta os tokens da instância local de geração e aplica o
template de chat ativo ao prompt completo. O CLI
reserva `IC_MAX_TOKENS` para a saída e verifica a janela da instância carregada.
`--context-window` pode impor um limite menor ou informar a janela quando o
servidor não retorna a configuração. [Contagem com o SDK do LM Studio](https://lmstudio.ai/docs/python/tokenization)

Quando o tokenizer está indisponível, o CLI identifica a contagem como estimada.
O cálculo combina um piso léxico, uma margem para o formato de chat e uma
razão ajustável com `--estimate-bytes-per-token` (padrão 4,0, calibrado nos
prompts de validação do Qwen 9B). O orçamento
inclui metadados e delimitadores. Trechos duplicados, overlaps de prosa e
templates profissionais marcados como vazios são descartados. Quando há
espaço para parte de um chunk, o CLI pode enviar parágrafos ou blocos completos
do início, preservando o ID original. Cada descarte mostra o motivo.

A resposta oral sai em streaming. O relatório separa fontes recuperadas,
trechos enviados e IDs que o modelo declarou ter citado. Uma citação declarada
identifica um trecho enviado. Verificar se esse trecho sustenta a afirmação
exige avaliação adicional. Os tempos mostram recuperação, construção do
prompt, primeiro token visível, geração total e latência ponta a ponta.
`--output-json` exporta a resposta completa, o orçamento, as latências, os
motivos de descarte e os IDs que o modelo declarou citar.

### Avaliar a geração

O [dataset de geração](evaluation/generation_golden.jsonl) reúne 30 perguntas
técnicas novas, dez por perfil. Por perfil, seis ficam na partição `dev` e
quatro na `final`. Cada pergunta tem critérios técnicos, penalidades por erros
conhecidos, trade-offs, referências e uma indicação de cobertura da base.

```bash
uv run interview-copilot rag evaluate-generation --split dev
uv run interview-copilot rag evaluate-generation --split final
```

O comando roda Qwen3.5 9B MLX e o Qwen 27B local, cada um com e sem RAG,
usando temperatura zero e limite de 384 tokens. O 9B usa o template local com
thinking desligado. O 27B usa `reasoning="off"` na API nativa. Cada geração
precisa reportar zero tokens de reasoning para entrar nos resultados. As
condições com RAG usam o perfil correspondente, top-k 5 e orçamento de
2.000 tokens de evidência. Use `--split all` para rodar ambas as partições
depois de fixar a configuração.

Cada resposta completa é salva em `runs/`. Repita o comando com o mesmo
diretório e dataset para continuar uma execução interrompida. `summary.json`
reúne medianas de latência e de tokens de saída por partição e condição.
`review.jsonl` contém respostas e rubricas sem os nomes dos modelos ou a
condição RAG. Para correção cega, copie o arquivo e preencha as listas
`met_required_points`, `present_technical_errors` e `met_tradeoffs` com os
índices dos itens, começando em 1. Use uma lista vazia quando nenhum item da
categoria se aplicar a uma resposta revisada.

```bash
uv run interview-copilot rag evaluate-generation --split final --ratings minhas-avaliacoes.jsonl
```

A nota técnica é a fração dos pontos obrigatórios atendidos após descontar
um ponto por erro técnico identificado, com piso de zero. Os trade-offs são
registrados separadamente. A importação usa a rubrica original e conserva a
distinção entre respostas revisadas e pendentes.

### Usar contexto profissional local

No app macOS, abra **My Professional Profile** e escolha **Import CV** para
um PDF com texto pesquisável, **Import Text** para um arquivo UTF-8 ou
**Paste Text**. Revise as sugestões, confirme os registros que deseja usar
e clique em **Save and Use Profile**. PDFs digitalizados sem texto podem
ser importados colando uma transcrição. O app usa PDFKit localmente.

O editor guarda os registros e seus trechos de origem em uma pasta privada
do Application Support. O PDF permanece no local de origem e o texto
integral fica disponível para pré-visualização enquanto o editor está aberto.
A gravação de sessões é pausada enquanto o perfil do editor está em uso,
pois as respostas podem reproduzir seus fatos. Para aproveitar um Candidate
TOML existente, selecione-o na barra lateral e use **Copy Selected Candidate TOML**
no editor. A origem escolhida no aplicativo vale para a próxima sessão.

Abra **Job Description** para colar, importar, editar ou remover a vaga
escolhida. O título e a empresa são opcionais. A descrição ajuda a ordenar
registros profissionais pertinentes quando existe um perfil selecionado.
O texto da vaga fica fora do prompt. O app aplica essas mudanças na
próxima sessão.

**Interview type** define o foco da entrevista independentemente de
**Knowledge profile**. O padrão **Mixed** acompanha a intenção da
pergunta. **HR** dá ênfase à trajetória e à comunicação, **Technical** à
implementação e à precisão, e **Hiring Manager** às decisões, à colaboração
e a riscos. Todos os tipos aceitam perguntas de outra natureza. No CLI,
use `--interview-type hr`, `technical`, `hiring-manager` ou `mixed`
em `live` e `rag answer`.

O fluxo pelo terminal continua disponível.

```bash
uv run interview-copilot rag professional import-cv "$HOME/Documents/curriculo.md"
mkdir -p professional/local
install -m 600 professional/templates/candidate.toml professional/local/candidate.toml
```

O importador aceita Markdown ou texto UTF-8 e guarda uma cópia privada em
`professional/local/resumes/`. A importação preserva o texto original. Edite
o TOML local e preencha apenas fatos que você pode confirmar. Cada registro
declara os perfis em que pode ser usado e um tipo. Use `experience` para
trabalho profissional, `professional_skill` para competências,
`personal_project` para projetos pessoais e `learning` para tecnologias
em aprendizado. Acrescente resultados documentados quando aplicável.
Um registro entra na recuperação após `confirmed = true`. Para associá-lo ao
currículo importado, preencha `resume` com o nome retornado pelo importador e
`resume_excerpt` com o trecho literal que sustenta o registro.

```bash
uv run interview-copilot rag answer "How would you implement offline sync in Flutter?" \
  --profile mobile --candidate professional/local/candidate.toml \
  --job-description professional/local/vaga.txt --professional-budget 600
```

`--candidate` ativa o contexto profissional para aquela execução e exige um
servidor LM Studio em loopback. A busca profissional usa a pergunta e os
perfis permitidos. A descrição opcional da vaga dá prioridade entre registros
com a mesma relevância para a pergunta. O texto bruto da vaga e do currículo
permanece nos arquivos locais. O prompt recebe os registros selecionados em
um bloco distinto dos trechos técnicos. Quando faltam fatos relevantes, o
modelo é orientado a explicar como abordaria o problema.

O orçamento profissional padrão é de 600 tokens e ambos os blocos precisam
caber na janela total do modelo. Quando usado junto com `--candidate`,
`--no-rag` desativa apenas a busca técnica. Guarde eventuais relatórios
pessoais de `--output-json` em `professional/local/`. O repositório inclui um
[template vazio](professional/templates/candidate.toml) e um
[exemplo fictício](professional/examples/candidate-fictional.toml).

## Próximos passos

- Etapa 2: validar o fluxo `live` em uma conversa real.
- Etapa 3: interface macOS (por exemplo, SwiftUI) mostrando a pergunta
  transcrita e a sugestão.
