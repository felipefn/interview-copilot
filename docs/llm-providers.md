# Arquitetura de provedores de geração

O contrato Python `GenerationProvider` identifica o provedor e o modelo, recebe mensagens preparadas e opções por requisição e oferece streaming síncrono e assíncrono. Um stream emite eventos `ContentDelta` conforme o texto fica disponível e um único `GenerationCompleted` após o evento terminal do servidor. Erros usam a hierarquia `LLMError`. O fechamento do gerador ou o cancelamento da tarefa assíncrona encerra a resposta HTTP. O término da inferência no servidor depende do provedor. Erros e cancelamentos encerram o stream sem emitir conclusão.

`LMStudioProvider` implementa esse contrato. O nome `LLMClient` continua disponível para CLI, Live, benchmarks e scripts existentes. Ambos os transportes mantêm o mesmo parser SSE e passam pelo mesmo adaptador de eventos para texto antes do processamento de resposta já usado pelo CLI e pelo Live.

| Transporte LM Studio | Requisição | Conclusão |
| --- | --- | --- |
| Nativo | `/api/v1/chat` com um par system/user, `store: false` e `reasoning: "off"` quando configurado | `chat.end`, com estatísticas quando fornecidas |
| Compatível com OpenAI | `/v1/chat/completions` com a sequência de mensagens, pedido de uso e a opção de template para desativar thinking quando configurada | `[DONE]`, após os eventos de conteúdo e o uso quando fornecido |

`OpenAIProvider` implementa o mesmo contrato por meio da Responses API oficial. Só conclui a geração após `response.completed`. Incompletude, recusa, falha e EOF sem confirmação preservam o desfecho de erro do aplicativo. O cancelamento fecha o stream. Os limites de saída e de chamadas são independentes da configuração local. [Avaliação e validação manual](../evaluation/openai-provider/REPORT.md)

`AnthropicProvider` implementa o mesmo contrato pela Messages API, com o SDK oficial `anthropic`. Recebe o texto por streaming e só conclui no `message_stop` com `stop_reason` `end_turn`. `max_tokens`, `refusal` e encerramento sem confirmação viram erros. Usa `effort: low` para respostas faladas. Com reasoning desligado, envia `thinking` `disabled` no Haiku 5.5 e `between_tools` no Sonnet 5.5. No Opus 5.5, que não desliga o thinking, e no Sonnet 5.5 com reasoning ativo, ativa o fallback de recusa `fallbacks: "default"` do servidor. A credencial vem do Keychain do app ou, sem chave salva, de `ANTHROPIC_API_KEY` ou de um login `ant auth login`. Os limites de saída e de chamadas por sessão são os mesmos da OpenAI.

Os dois transportes LM Studio usam o provedor `lm-studio`. `openai` em `IC_LMSTUDIO_BACKEND` seleciona o protocolo compatível do LM Studio. Os padrões de modelos, prompts e opções por transporte continuam os mesmos.

## Configuração

| Campo | Configuração Python | Compatibilidade |
| --- | --- | --- |
| Provedor | `IC_GENERATION_PROVIDER` | `lm-studio` é o padrão. `openai` seleciona OpenAI Cloud e `anthropic` seleciona a Claude API (padrão `claude-sonnet-5-5`). |
| Modelo | `IC_GENERATION_MODEL` | LM Studio usa `IC_LMSTUDIO_MODEL` e então o padrão de projeto. A opção Cloud usa `gpt-5.4-mini` por padrão. |
| Endpoint local de geração | `IC_GENERATION_BASE_URL` | LM Studio usa `IC_LMSTUDIO_BASE_URL` na ausência de override. OpenAI usa o endpoint oficial fixo. |
| Endpoint de embeddings | `IC_LMSTUDIO_BASE_URL` | Mantém a configuração e o modelo `IC_EMBEDDING_MODEL` existentes. |
| Limites OpenAI | `IC_OPENAI_MAX_OUTPUT_TOKENS`, `IC_OPENAI_MAX_CALLS` | Padrões de 1.024 tokens e 10 tentativas por sessão. |
| Transporte e opções | `IC_LMSTUDIO_BACKEND`, `IC_DISABLE_THINKING`, `IC_MAX_TOKENS` | Os mesmos valores e precedências do LM Studio continuam válidos. |

O Swift persiste provedor, modelo, transporte e endpoint em campos separados. Arquivos de preferências anteriores recebem `lm-studio` quando falta o campo. Live e Check Backend passam a mesma configuração ao processo Python, prevalecendo sobre as variáveis herdadas. O endereço local da sessão continua configurando embeddings e geração LM Studio. O CLI permite separar esses endereços para LM Studio. A chave OpenAI vem de `OPENAI_API_KEY` no CLI e do Keychain no app.

## Capacidades e métricas

- As capacidades descrevem streaming, cancelamento da conexão, execução via endpoint local ou remoto, controle de reasoning, tokenizer e possibilidade de receber métricas de tokens e inferência. A possibilidade de configurar reasoning depende do transporte e da aceitação pelo modelo.
- O Context Builder continua definindo a janela efetiva a partir do runtime de tokenização e de eventuais limites locais. CLI com RAG e Live passam esse valor ao adaptador. A janela é opcional para os demais usos. O limite máximo de saída do modelo permanece desconhecido. `IC_MAX_TOKENS` continua sendo um limite solicitado.
- O pipeline de preparação usa `TokenCounter`, `EmbeddingProvider` e o resultado do retrieval antes de chamar o contrato de geração. O provedor recebe as mensagens prontas. A sondagem do tokenizer consulta o modelo e o endereço de geração, com a mesma estimativa local quando necessário. Os embeddings têm contrato e endpoint próprios.
- Eventos de conclusão diferenciam métricas medidas, estimadas e indisponíveis. O adaptador LM Studio só marca como medidas as contagens e durações válidas informadas pelo servidor. Campos ausentes usam `null`, e zero é válido quando reportado pelo servidor. A medição local de latência continua separada. Respostas montadas diretamente pelo Professional Grounding deixam o tempo de geração ausente.
- O Answer Inspector continua opt-in. Registra a identidade do provedor, mantém a distinção entre contagens estimadas e medidas e só recebe o texto visível depois do filtro de reasoning. A contagem de tokens de reasoning é uma métrica numérica.

## Fronteiras específicas do LM Studio

- A seleção de instância, o aquecimento e a resolução da janela ainda usam o catálogo nativo. O runtime OpenAI estima tokens localmente e aplica parâmetros opcionais conforme as capacidades conhecidas do modelo. O ajuste de template do Qwen e o parâmetro nativo do LM Studio pertencem ao adaptador e à configuração de lançamento do LM Studio.
- A sondagem local usa o catálogo do transporte selecionado. No OpenAI, o Check Backend consulta os metadados do modelo na API oficial. Ambas as verificações dispensam geração. Os eventos Live, a configuração usada na regeneração e os códigos de erro do SwiftUI continuam compatíveis.

## Limites de privacidade

- O Live exige HTTP loopback para geração LM Studio e para embeddings sempre que a estratégia os usa. BM25 e sessões sem RAG trabalham sem embeddings. O adaptador OpenAI exige autorização explícita de sessão antes de transmitir a pergunta.
- O LM Studio local recebe a pergunta e os trechos de contexto que o pipeline seleciona para a resposta. A descrição da vaga participa do ranking local e o arquivo integral fica fora da requisição. O histórico SQLite e o áudio permanecem fora da API de geração. Perguntas anteriores selecionadas pelo Live podem integrar o contexto de uma resposta local. A tradução continua local no macOS.
- O pipeline aplica a seleção de dados antes de montar a requisição OpenAI. Os controles extras autorizam uma pergunta anterior para follow-ups, excertos técnicos e registros profissionais confirmados. Áudio, transcrição contínua, currículo original, vaga integral, banco de histórico e diagnósticos ficam no dispositivo. O servidor LM Studio selecionado para embeddings precisa executar localmente.
- O Answer Inspector continua exigindo habilitação explícita. Os relatórios podem conter perguntas, trechos profissionais e contexto selecionado. A inspeção é local para os dois provedores e tem consentimento próprio.

## Validação da arquitetura com LM Studio

| Verificação | Resultado |
| --- | --- |
| Python | 269 aprovados, incluindo quatro regressões adicionadas nesta revisão |
| Swift App | 60 aprovados e um ensaio opt-in de áudio não executado |
| Swift Capture | 6 aprovados |
| Reabertura do histórico SQLite | 10 execuções isoladas aprovadas, além do teste na suíte Swift App |

A revisão reaproveitou os testes de Adaptive RAG V2, Professional Grounding, estilos, tradução, navegação, regeneração, diagnóstico e inspeção. As regressões adicionais verificam a precedência da configuração, o isolamento entre endereço de geração, tokenizer e embeddings, e o bloqueio de destinos externos antes da entrega de mensagens e da preparação da sessão Live.

Na validação anterior com o Qwen 9B instalado, os dois transportes concluíram a mesma pergunta fictícia. Ambos reportaram 305 tokens de entrada. O nativo reportou 62 de saída e tempo até o primeiro token, e o compatível reportou 70 de saída com tempo de inferência indisponível. O transporte nativo exigiu o padrão de reasoning do modelo, conforme a configuração Swift existente. A revisão não repetiu essas gerações.

Na execução anterior, o teste de recuperação do SQLite registrou `.unavailable` uma vez e passou na reexecução serial. O teste cria um banco temporário, verifica que um segundo ator é bloqueado durante a sessão ativa e depois reabre o banco. O lock é liberado na desalocação do banco. A exceção também pode vir de outras etapas de abertura, e o log não identifica qual ocorreu naquela execução. O teste usa apenas a camada Swift de histórico, sem backend, geração, configuração de provedor ou rede. A falha não se repetiu em dez rodadas isoladas nem na suíte completa desta revisão. O código de SQLite permaneceu intacto.
