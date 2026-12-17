# Arquitetura de provedores de geração

O contrato Python `GenerationProvider` identifica o provedor e o modelo, recebe mensagens preparadas e opções por requisição e oferece streaming síncrono e assíncrono. Um stream emite eventos `ContentDelta` conforme o texto fica disponível e um único `GenerationCompleted` após o evento terminal do servidor. Erros usam a hierarquia `LLMError`. O fechamento do gerador ou o cancelamento da tarefa assíncrona encerra a resposta HTTP. O término da inferência no servidor depende do provedor. Erros e cancelamentos encerram o stream sem emitir conclusão.

`LMStudioProvider` implementa esse contrato. O nome `LLMClient` continua disponível para CLI, Live, benchmarks e scripts existentes. Ambos os transportes mantêm o mesmo parser SSE e passam pelo mesmo adaptador de eventos para texto antes do processamento de resposta já usado pelo CLI e pelo Live.

| Transporte LM Studio | Requisição | Conclusão |
| --- | --- | --- |
| Nativo | `/api/v1/chat` com um par system/user, `store: false` e `reasoning: "off"` quando configurado | `chat.end`, com estatísticas quando fornecidas |
| Compatível com OpenAI | `/v1/chat/completions` com a sequência de mensagens, pedido de uso e a opção de template para desativar thinking quando configurada | `[DONE]`, após os eventos de conteúdo e o uso quando fornecido |

As variáveis `IC_LMSTUDIO_*`, `IC_MAX_TOKENS` e `IC_DISABLE_THINKING` continuam em uso. A compatibilidade com OpenAI é o nome do protocolo do endpoint do LM Studio. Os dois transportes usam a mesma identidade de provedor `lm-studio`. Métodos, prompts, modelos e configuração padrão de lançamento foram preservados.

## Capacidades e métricas

- As capacidades descrevem streaming, cancelamento da conexão, execução via endpoint local ou remoto, controle de reasoning, tokenizer e possibilidade de receber métricas de tokens e inferência. A possibilidade de configurar reasoning depende do transporte e da aceitação pelo modelo.
- O Context Builder continua definindo a janela efetiva a partir do runtime de tokenização e de eventuais limites locais. CLI com RAG e Live passam esse valor ao adaptador. A janela é opcional para os demais usos. O limite máximo de saída do modelo permanece desconhecido. `IC_MAX_TOKENS` continua sendo um limite solicitado.
- O tokenizer do SDK é uma possibilidade em HTTP loopback. A disponibilidade efetiva continua sendo verificada pelo runtime, com a mesma estimativa local quando a verificação falha. Os embeddings e o retrieval continuam usando a implementação local existente.
- Eventos de conclusão diferenciam métricas medidas, estimadas e indisponíveis. O adaptador LM Studio só marca como medidas as contagens e durações válidas informadas pelo servidor, incluindo zero. A medição local de latência continua separada. O modelo solicitado e a instância reportada podem diferir.
- O Answer Inspector continua opt-in. Registra a identidade do provedor, mantém a distinção entre contagens estimadas e medidas e só recebe o texto visível depois do filtro de reasoning. A contagem de tokens de reasoning é uma métrica numérica.

## Fronteiras específicas do LM Studio

- A seleção de instância, o aquecimento e a resolução da janela ainda usam o catálogo nativo. A aplicação continua entrando pelo LM Studio. A inicialização para um futuro provedor deverá ligar a seleção do modelo ao contrato e definir como escolher o runtime de tokenização.
- O cliente preserva a sondagem de catálogo usada pelo CLI e agora distingue modelo disponível, ausente e erro de consulta. Essa consulta não carrega o modelo nem testa inferência. O Check Backend do Swift usa as sondagens próprias de catálogo e configuração. A integração SwiftUI continua recebendo os mesmos eventos Live.
- Mensagens de erro Live continuam usando os códigos e orientações existentes do LM Studio. A interface e a política de privacidade da geração permanecem as mesmas. A arquitetura desta etapa inclui apenas o adaptador LM Studio.

## Validação

| Verificação | Resultado |
| --- | --- |
| Python | 265 aprovados, incluindo sete testes novos |
| Swift App | 60 aprovados e um ensaio opt-in de áudio não executado |
| Swift Capture | 6 aprovados |
| Qwen 9B instalado, API nativa síncrona | Conteúdo e conclusão. 305 tokens de entrada, 62 de saída e tempo até o primeiro token reportados |
| Qwen 9B instalado, API compatível assíncrona | Conteúdo e conclusão. 305 tokens de entrada e 70 de saída reportados. Tempo de inferência indisponível |

As duas gerações locais usaram a mesma pergunta fictícia. O teste nativo usou o padrão de reasoning do modelo, como no lançamento Swift desse modelo. O pedido inicial de `reasoning: "off"` no transporte nativo retornou HTTP 400. O transporte compatível aceitou o ajuste de template. Os ensaios verificam o contrato com o servidor real. A suíte Python verifica também cancelamento determinístico, interrupção antes do fim, erro seguro, disponibilidade pelo catálogo e procedência da telemetria.

A primeira execução do Swift App registrou `.unavailable` no teste de reabertura do histórico. O teste e a suíte passaram na reexecução serial, sem alteração no código Swift.
