# OpenAI Provider Integration

Avaliação de 17 de dezembro de 2026.

## Resultados

| Verificação | Resultado |
| --- | --- |
| Python | 282 testes aprovados, incluindo 13 novos testes de integração simulada |
| App macOS | 64 testes aprovados e um ensaio opt-in com áudio e Qwen ignorado |
| Swift Capture | 6 testes aprovados |
| Check Backend CLI | `openai_credential_missing` com projeto válido e sem inferência. |
| Gerações reais OpenAI | 0. A variável `OPENAI_API_KEY` estava ausente do ambiente de execução. |
| Keychain | Leitura simulada no Check Backend e no lançamento. A interface e a implementação de salvar, substituir e remover foram compiladas. O teste manual do armazenamento no Keychain fica pendente. |

Os testes Python passaram pelo SDK instalado (`openai==3.46.0`) com respostas HTTP e SSE simuladas. Cobriram deltas, confirmação terminal, EOF prematuro, falha, recusa, limite de saída, cancelamento e fechamento da conexão, erros sanitizados, uso de tokens, preço, orçamento de chamadas, consentimento e seleção dos dados. Os testes Swift verificaram a classificação do Check Backend, a autorização por sessão, a exclusão do consentimento das preferências, o bootstrap da chave antes dos comandos JSON Lines e a leitura das métricas opcionais.

As suítes existentes cobriram os dois transportes do LM Studio, Adaptive RAG V2, Professional Grounding, Knowledge Profiles, Interview Types, Answer Styles, tradução local, Live, regeneração, histórico e Answer Inspector. Os templates de geração foram preservados. Os testes Swift foram executados com o toolchain do Xcode e cache de módulos em um diretório temporário gravável.

## Decisões e limitações

- **Geração.** LM Studio é o padrão. OpenAI usa o endpoint oficial da Responses API com o SDK existente, em modo de streaming de texto. O app e o CLI aceitam um ID de modelo configurável. O padrão da opção cloud é `gpt-5.4-mini`. A integração envia `reasoning.effort=none` quando solicitado e confirmado para o modelo. Outros modelos usam seus padrões. Modelos sem metadados conhecidos usam uma janela de trabalho estimada de 8.192 tokens para a montagem local do prompt. [Responses API Python](https://developers.openai.com/api/reference/python/resources/responses/methods/create), [guia de reasoning](https://developers.openai.com/api/docs/guides/reasoning).
- **Estados terminais.** A confirmação é `response.completed` com status concluído. Encerramento sem confirmação, recusa, `response.incomplete`, `response.failed` e `error` seguem o fluxo de falha. Deltas já publicados ficam associados à tentativa incompleta. O cancelamento fecha a conexão local. O término da inferência no servidor depende do provedor. Cada tentativa externa ocupa uma vaga no limite da sessão, inclusive uma tentativa cancelada ou com falha após iniciar a requisição. Retries automáticos do SDK ficam desativados. [Guia de streaming](https://developers.openai.com/api/docs/guides/streaming-responses), [eventos SSE](https://developers.openai.com/api/reference/resources/responses/streaming-events).
- **Credenciais.** O CLI lê `OPENAI_API_KEY` do ambiente. O app usa um item de senha genérica do macOS Keychain. O lançamento entrega a chave ao processo Python por um pipe privado e o processo de captura recebe o ambiente sem a chave. O Check Backend consulta somente os metadados do modelo e diferencia chave ausente, autenticação inválida, acesso negado, modelo indisponível, conexão, quota e falhas do serviço. Um resultado positivo confirma a consulta dos metadados. O acesso efetivo à Responses API e a cobrança são verificados pela geração autorizada. [Consulta de modelo](https://developers.openai.com/api/reference/resources/models/methods/retrieve), [erros da API](https://developers.openai.com/api/docs/guides/error-codes).
- **Privacidade.** Cada sessão cloud requer autorização para prática ou uso permitido. A pergunta preparada é necessária para gerar. Os controles adicionais liberam uma pergunta anterior interpretada para follow-ups recentes, excertos técnicos selecionados e registros profissionais confirmados. Os controles adicionais começam desligados no app. A captura, a tradução, o tokenizer aproximado e o retrieval ficam locais. Embeddings continuam no LM Studio em loopback. Áudio, transcrição contínua, currículo original, descrição integral da vaga, banco de histórico e diagnósticos ficam fora do pedido de geração. A API recebe `store=false`. As políticas de retenção da OpenAI, incluindo as de monitoramento, continuam aplicáveis. [Controles de dados da OpenAI](https://developers.openai.com/api/docs/guides/your-data).
- **Métricas.** O pipeline registra a latência até liberar o primeiro conteúdo visível, o tempo total e os tokens reportados de entrada, saída e reasoning. A estimativa em USD usa as tarifas padrão de entrada, entrada em cache e saída de GPT‑5.4 mini e GPT‑5.2, incluindo os snapshots catalogados. Os tokens de reasoning integram o total de saída para o cálculo. A estimativa trata a entrada como não cacheada quando a API omite a contagem de cache. Modelos sem tarifa conhecida e tentativas sem dados de uso ficam sem estimativa. O acumulado soma as tentativas com tarifa e uso disponíveis e mostra quantas foram calculadas. O valor exibido é uma estimativa. [Preços da API](https://developers.openai.com/api/docs/pricing), [GPT‑5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [GPT‑5.2](https://developers.openai.com/api/docs/models/gpt-5.2).
- **Limites.** OpenAI começa com 1.024 tokens de saída e 10 chamadas por processo Live ou REPL. `rag answer` é uma execução de uma resposta. Verificar os metadados do modelo fica fora desse orçamento de geração. O limite de saída da Responses inclui reasoning quando o modelo o produz. Regenerar explicitamente usa outra tentativa. Respostas montadas localmente pelo Professional Grounding podem ser concluídas sem fazer uma chamada cloud. [Parâmetros da Responses API](https://developers.openai.com/api/reference/python/resources/responses/methods/create).

## Validação manual com autorização para chamadas pagas

Execute um dos fluxos abaixo com perguntas fictícias e limite de três gerações.

### CLI

Na raiz do projeto, importe a chave localmente no ambiente. Em zsh, a leitura interativa abaixo oculta a digitação.

```zsh
read -rs 'OPENAI_API_KEY?Chave OpenAI: '
printf '\n'
export OPENAI_API_KEY
export IC_GENERATION_PROVIDER=openai
export IC_GENERATION_MODEL=gpt-5.4-mini
export IC_OPENAI_MAX_OUTPUT_TOKENS=1024
export IC_OPENAI_MAX_CALLS=3
uv run --no-sync interview-copilot check-backend --profile mobile --no-rag --verify-openai
uv run --no-sync interview-copilot --cloud-authorized --share-question
```

Envie uma vez cada pergunta no REPL.

1. Básica técnica. “What is a hash map?”
2. Avançada técnica. “How would you design an idempotent offline outbox when a client can lose acknowledgements and retry after a restart?”
3. Comportamental. “How would you handle disagreement over whether to delay a fictitious release after a reliability regression?”

Confira o streaming, o encerramento e as métricas de cada resposta. O resumo da terceira tentativa mostra o acumulado e o total de chamadas. Ao sair, execute `unset OPENAI_API_KEY`.

### App macOS

1. Selecione **OpenAI — Cloud**, informe um ID de modelo e salve a chave no campo seguro. Use **Verify Key and Model**. A remoção e a substituição podem ser verificadas com novas consultas de metadados.
2. Configure **Calls per session** como 3 e mantenha os registros profissionais desligados. Para um roteiro só de geração, desative RAG. Para exercitar evidências técnicas, inicie LM Studio localmente e selecione esse compartilhamento na autorização.
3. Inicie **Start Practice Session**, revise os campos no diálogo e escolha **Authorize and Start**. Use as mesmas três perguntas com uma fonte de captura autorizada. Observe a contagem de chamadas, o tempo até o primeiro conteúdo e as estimativas. Para testar cancelamento, cancele uma das três tentativas enquanto o texto aparece.
4. Encerre a sessão e confira que uma nova sessão pede autorização novamente. Remova a credencial de teste pelo botão **Remove Key** quando terminar.
