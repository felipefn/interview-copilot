# Edit Question & Regenerate

## Arquitetura e comportamento

O editor Live abre a partir da versão selecionada e mantém o rascunho separado da transcrição. **Restore Original** preenche o editor com o texto original da pergunta. **Cancel** descarta o rascunho antes do envio. Abrir o editor fixa a seleção, de modo que transcrições e perguntas novas continuam chegando sem substituir a pergunta em edição. O envio aguarda confirmação do backend antes de fechar o editor.

**Regenerate Answer** permite usar a transcrição original, a interpretação automática de uma versão que a tenha produzido ou uma correção manual. O menu também permite reutilizar a correção de uma versão anterior. Quando há uma geração em andamento, a interface permite continuar editando e indica que é possível esperar ou cancelar a geração pelos controles existentes. Pedidos simultâneos são rejeitados pelo backend e a repetição de um ID já aceito é ignorada.

Cada regeneração recebe um novo ID de geração e continua na pergunta original. O pipeline reutiliza a configuração ativa e reexecuta planejamento, retrieval, construção de contexto e geração. O texto explicitamente escolhido segue para a montagem da pergunta sem passar pela reescrita lexical. Intenções e consultas de retrieval continuam passando pelo planejamento existente. As respostas anteriores mantêm seus estados, fontes, métricas e Answer Inspector. O seletor exibe o número e o estado de cada versão, e a ação de cópia usa a resposta selecionada.

## Protocolo e persistência

O protocolo JSON Lines v1 adiciona `answer.regenerate` com ID da versão de referência, origem do texto e correção quando aplicável. O backend valida a referência na sessão e aceita correções de até 2.048 bytes UTF-8. `answer.started` carrega a transcrição original, os campos opcionais de proveniência e a configuração de perfil, modelo, estilo, nível de inglês e profundidade técnica. `question.normalized` informa o texto preparado para a versão. Clientes e sessões que omitem os campos opcionais continuam legíveis. [Protocolo Live](../../docs/live-json-protocol.md)

Com o histórico ativado, cada geração registra proveniência, configuração e o texto utilizado no payload JSON existente do SQLite. A linha da pergunta original e o esquema do banco são preservados. Os exports incluem os novos dados e o JSONL anonimizado omite o ID da geração de origem. O histórico desativado mantém as versões apenas em memória. Os diagnósticos continuam sob opt-in separado e permanecem em memória, com exportação explícita.

## Validação na janela SwiftUI

Uma compilação descartável abriu a janela real e usou áudio sintético do sistema, perfil AI e Qwen 3.5 9B MLX em LM Studio local. A automação abriu **Edit Question** por clique, inseriu a correção no editor nativo, reproduziu uma segunda fala e acionou **Regenerate Answer** por clique.

- O editor manteve a correção e a seleção enquanto o app transcrevia a segunda fala.
- A versão 2 usou exatamente a correção sobre índices de cobertura em PostgreSQL. O backend registrou a configuração efetiva. A versão retornou fontes e métricas, e seu Inspector apresentou a resposta correspondente.
- Após Stop, a versão 1 continuou acessível com sua própria resposta e seu Inspector. A transcrição original foi preservada e a pasta isolada de SQLite permaneceu ausente.

O cenário levou cerca de 17 segundos a partir da captura pronta. A regeneração levou 5,82 s no backend, com primeiro conteúdo visível em 2,36 s. Esses tempos descrevem a execução local. [Evidência](window-validation.jsonl) · [Automação](RegenerationHarness.swift) · [Compilação](build-fixture.sh)

Para reproduzir com a sessão gráfica, captura local e LM Studio disponíveis, execute na raiz do projeto.

```sh
fixture=$(mktemp -d /private/tmp/ic-regeneration.XXXXXX)
sh evaluation/question-regeneration/build-fixture.sh "$fixture"
env IC_REGEN_DIRECTORY="$fixture" IC_REGEN_PROJECT="$PWD" IC_TEMPERATURE=0 \
  "$fixture/Regeneration Fixture.app/Contents/MacOS/InterviewCopilot"
```

## Testes

**302 testes aprovados**, incluindo a integração Swift App com áudio sintético e Qwen local.

| Suíte | Aprovados |
| --- | ---: |
| Python | 249 |
| Swift App | 47 |
| Swift Capture | 6 |

Os cenários determinísticos cobrem os três modos de regeneração, uso literal da correção no prompt, comandos inválidos, deduplicação, geração ocupada, cancelamento e falha, nova pergunta durante a edição, restauração e descarte do rascunho, deltas atrasados e histórico com e sem consentimento. A suíte mantém a cobertura de eventos legados, SQLite e transferência do Inspector por geração.

## Arquivos alterados nesta etapa

| Área | Arquivos |
| --- | --- |
| Backend | `src/interview_copilot/live.py`, `src/interview_copilot/live_protocol.py`, `src/interview_copilot/llm/streaming.py`, `src/interview_copilot/rag/live_answer.py`, `docs/live-json-protocol.md` |
| Estado Swift | `macos-app/Sources/InterviewCopilotCore/Models/{BackendProtocol,LiveQuestion,SessionHistory}.swift`, `macos-app/Sources/InterviewCopilotCore/ViewModels/SessionViewModel.swift` |
| Serviços Swift | `macos-app/Sources/InterviewCopilotCore/Services/{DemoBackendClient,SessionHistoryRecorder,HistoryExport}.swift` |
| Interface | `macos-app/Sources/InterviewCopilot/Views/{PracticeView,HistoryView}.swift` |
| Testes | `tests/{test_live_protocol,test_live_rag}.py`, `macos-app/Tests/InterviewCopilotCoreTests/SessionTests.swift` |
| Avaliação | `evaluation/question-regeneration/{REPORT.md,RegenerationHarness.swift,build-fixture.sh,window-validation.jsonl}` |

## Limitações restantes

A regeneração exige uma sessão Live ativa com backend local. Depois de Stop é possível navegar e copiar as versões existentes. Regenerar uma pergunta antiga usa o contexto anterior que ainda estiver disponível na janela de conversa do backend. A pergunta da versão de referência continua disponível mesmo após expirar esse contexto. A interpretação automática pode ser reutilizada selecionando a versão que a produziu.
