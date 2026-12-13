# Job Description & Interview Modes

## Vaga e armazenamento

**Job Description** abre um editor SwiftUI com texto livre, importação UTF-8, revisão da descrição escolhida, título e empresa opcionais e confirmação para remover. **Save and Use** seleciona o documento salvo para a próxima sessão. O app usa um único URL de vaga. Arquivos de texto e Markdown selecionados anteriormente continuam legíveis. Salvar pelo editor cria uma cópia local gerenciada e preserva o arquivo externo. Remover um arquivo externo da seleção deixa o original em seu local. A vaga pode ser cadastrada sem perfil profissional. Nesse caso, o backend deixa o ranking profissional inativo.

O app grava texto e metadados juntos em um arquivo `.interview-job.json` no Application Support. O armazenamento reutiliza a proteção do perfil profissional, com diretório `0700`, arquivo `0600`, gravação atômica e detecção de mudanças concorrentes. O app pede exclusão da pasta de backups quando suportado pelo sistema. Arquivos gerenciados são ignorados pelo Git. Preferências guardam o URL selecionado e o tipo de entrevista.

O backend recebe apenas o corpo da vaga para desempate entre registros profissionais pertinentes. O título e a empresa ficam disponíveis para consulta no editor. O corpo, incluindo requisitos, responsabilidades esperadas e instruções indesejadas, fica fora do prompt, dos metadados das gerações e do Inspector. A origem dos fatos continua sendo o registro profissional confirmado. Conteúdo técnico e respostas hipotéticas seguem seus próprios caminhos. A política de histórico do perfil profissional gerenciado permanece aplicada e a interface mantém sua indicação de pausa.

## Tipos de entrevista

| Tipo | Preparação e resposta |
| --- | --- |
| HR | Prioriza trajetória, comunicação, colaboração e desenvolvimento. Para uma apresentação geral reconhecida, usa até dois registros confirmados do perfil técnico ativo e entrega trechos literais identificados por categoria. Perguntas genéricas reconhecidas sobre motivações, preferências ou salário recebem uma orientação condicional. Nessas perguntas, a busca técnica é dispensada. Para pedidos comportamentais específicos, STAR só é sugerido quando a pergunta pede um relato e o registro sustenta as quatro partes. |
| Technical | Prioriza mecanismos, precisão, implementação, arquitetura, diagnóstico e trade-offs. Usa o Adaptive RAG V2 existente. Perguntas sobre experiência pessoal ainda podem receber registros pertinentes. |
| Hiring Manager | Dá ênfase a decisões, limites de responsabilidade, riscos, planejamento, comunicação e impacto. Orienta o modelo a manter hipóteses no condicional e atribuir liderança ou gestão apenas quando sustentadas por registros confirmados. |
| Mixed | É o padrão. Mantém o roteamento por intenção do Question Understanding e Professional Grounding. Uma sessão pode alternar entre questões técnicas, profissionais e comportamentais. |

Uma pergunta técnica em HR continua usando a recuperação técnica quando pede conteúdo técnico. O atalho de HR é restrito a formulações completas de apresentação ou preferências e não intercepta perguntas compostas. A classificação continua determinística. Nenhum algoritmo de busca, ranking técnico ou seleção do Adaptive RAG V2 foi alterado.

## Configuração e protocolo

Interview Type é independente de Knowledge Profile, estilo, nível de inglês, profundidade técnica, perfil profissional e vaga. A configuração é desabilitada na interface durante a sessão. O backend usa o tipo e o contexto carregados na abertura do pipeline, inclusive ao regenerar. A próxima sessão aplica as mudanças.

Os comandos `live` e `rag answer` aceitam `--interview-type mixed|hr|technical|hiring-manager`. O protocolo JSON Lines v1 adiciona campos opcionais a `session.started` e a `answer.started.configuration`. As configurações antigas usam Mixed. Os eventos e gerações antigos continuam legíveis quando o campo está ausente. O tipo efetivo aparece no painel Live, no Inspector opt-in e nos metadados de cada geração quando disponíveis. [Protocolo Live](../../docs/live-json-protocol.md)

## Validação SwiftUI e exemplos

Uma compilação descartável abriu a janela real, editou a vaga fictícia pelo campo nativo, salvou a descrição antes de escolher um perfil profissional e iniciou quatro sessões com Qwen 3.5 9B MLX em localhost. A automação aplicou cada tipo pelo binding do seletor renderizado. O Knowledge Profile permaneceu em AI nas quatro execuções. A remoção foi exercitada pela ação do editor. Foi usada uma geração por tipo, com fala sintética.

| Tipo | Evidência técnica incluída | Registros profissionais incluídos | Exemplo e observações |
| --- | ---: | ---: | --- |
| HR | 0 | 1 | No ensaio inicial, o modelo preservou a referência a 12 tarefas simuladas, mas inventou especialização, recência, liderança e motivação. O replay da implementação final produziu “I tested a durable outbox in an isolated workshop”, seguido das ações e do resultado registrados. |
| Technical | 2 | 0 | Explicou que o índice reduz a necessidade de varrer toda a tabela e acrescenta trabalho de atualização nas escritas. |
| Hiring Manager | 0 | 0 | Para rollback, respondeu no condicional, propondo sinais de erro e latência, avaliação de impacto e coordenação com Product e SRE. |
| Mixed | 0 | 1 | Usou o teste de outbox e as 12 tarefas simuladas. Também extrapolou o escopo do teste ao afirmar que o candidato nunca havia implantado o padrão em produção. A regra de fundamentação passou a explicitar que a ausência de experiência não pode ser inferida do registro. |

O Inspector confirmou o tipo, os IDs dos registros incluídos e o uso da vaga apenas no ranking do cenário Mixed. O marcador da descrição e sua instrução de alegar impacto ficaram fora do prompt, do Inspector e das quatro respostas. O histórico permaneceu pausado com o perfil gerenciado e nenhum SQLite foi criado.

Depois das quatro gerações, o cenário HR foi repetido na janela com um launcher que rejeita chamadas ao método de geração. O Inspector registrou `confirmed_overview`. O replay confirmou a correção da apresentação sem consumir uma quinta geração. A primeira amostra HR e a saída Mixed mostram os limites da geração livre. As quatro execuções exercitam a integração e oferecem exemplos, sem medir qualidade geral. [Quatro gerações](window-validation.jsonl) · [Replay HR](hr-replay.jsonl) · [Automação](JobModesHarness.swift) · [Compilação](build-fixture.sh)

## Testes

**318 testes aprovados** nas suítes regulares.

| Suíte | Aprovados |
| --- | ---: |
| Python | 258 |
| Swift App | 54 |
| Swift Capture | 6 |

O teste opt-in de áudio do Swift App ficou desativado para manter o limite de quatro gerações. A integração de áudio e modelo foi exercitada na avaliação da janela.

Os cenários determinísticos cobrem importação, edição, remoção, permissões e conflito de gravação da vaga, preferências legadas, separação do perfil AI e do modo, serialização v1, metadados do Inspector, recuperação técnica nos quatro modos, contexto profissional e hipotético, desempate por vaga, instruções indesejadas e saída HR sem chamar o modelo.

## Arquivos alterados

| Área | Arquivos |
| --- | --- |
| SwiftUI | `macos-app/Sources/InterviewCopilot/Views/{JobDescriptionEditor,PracticeView,SidebarView}.swift` |
| Núcleo Swift | `macos-app/Sources/InterviewCopilotCore/Models/{SessionConfiguration,BackendProtocol,LiveQuestion,AnswerInspection}.swift`, `Services/{JobDescriptionStore,PrivateDocumentFile,ProfessionalProfileStore,BackendLaunch,BackendDiagnostics,HistoryExport}.swift`, `ViewModels/SessionViewModel.swift` |
| Python | `src/interview_copilot/{job_description,answer_presentation,diagnostics,live,live_protocol}.py`, `src/interview_copilot/rag/{answer,answer_prompt,cli,inspection,live_answer,professional_grounding}.py` |
| Testes | `tests/test_interview_modes.py`, `macos-app/Tests/InterviewCopilotCoreTests/{BackendDiagnosticsTests,JobDescriptionTests,ProtocolTests,SettingsTests}.swift` |
| Documentação e avaliação | `README.md`, `.gitignore`, `docs/live-json-protocol.md`, `evaluation/job-interview-modes/` |

## Limitações restantes

O cadastro aceita até 512 KiB de texto UTF-8. A descrição fica restrita ao desempate de registros pertinentes, então não produz uma análise da empresa ou das responsabilidades da vaga. As regras de HR reconhecem um conjunto delimitado de perguntas em inglês. Nas perguntas livres, o modelo ainda pode extrapolar mesmo diante de instruções e evidências precisas. O replay determinístico cobre a apresentação geral reconhecida, não a totalidade das perguntas de HR. A remoção alcança o documento ativo do app. Arquivos externos, snapshots e backups preexistentes podem manter cópias.

## Reprodução

Na raiz do projeto com LM Studio local e captura de áudio disponíveis, compile e execute a janela descartável. Na implementação final, a apresentação de HR usa o caminho determinístico.

```sh
fixture=$(mktemp -d /private/tmp/ic-job-modes.XXXXXX)
sh evaluation/job-interview-modes/build-fixture.sh "$fixture"
env IC_JI_DIRECTORY="$fixture" IC_JI_PROJECT="$PWD" IC_TEMPERATURE=0 IC_MAX_RETRIES=0 \
  "$fixture/Job Modes Fixture.app/Contents/MacOS/InterviewCopilot"
```

Para repetir só HR com bloqueio de geração, copie `replay-no-generation.sh` para `$fixture/python`, torne o arquivo executável e rode a mesma janela com `IC_JI_MODES=hr`, `IC_JI_REPLAY_LAUNCHER="$fixture/python"` e `IC_JI_REAL_PYTHON="$PWD/.venv/bin/python"`.
