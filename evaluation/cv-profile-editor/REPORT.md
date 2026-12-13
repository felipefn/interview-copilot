# CV Import & Professional Profile Editor

## Arquitetura e extração

**My Professional Profile** abre um editor SwiftUI com importação de PDF, arquivo UTF-8 e texto colado. PDFKit lê todas as páginas fora da thread da interface, com acesso ao arquivo selecionado durante a operação. O preview mantém o texto extraído por página. PDFs inválidos, bloqueados ou sem texto extraível recebem mensagens distintas. Para um PDF digitalizado, a alternativa é colar a transcrição.

A extração é determinística. Reconhece cabeçalhos em inglês e português e divide o conteúdo em blocos. Títulos, empresas, cargos, períodos, competências, tecnologias, responsabilidades e resultados vêm do próprio texto. Campos que usam rótulos explícitos são estruturados separadamente. Blocos sem categoria reconhecível ficam disponíveis para classificação. Cada sugestão mantém o trecho de origem e, para PDFs, o número da página. A etapa de importação faz zero chamadas ao Qwen. Instruções no documento passam apenas pelo parser de texto e pela revisão, sem interpretação como comandos. Requisitos de vaga seguem em uma fonte separada.

## Revisão e integração

Uma importação acrescenta registros pendentes. Duplicatas textuais ficam sinalizadas para decisão do usuário. O editor permite preencher campos, mudar a categoria, ajustar os perfis de prática, confirmar, rejeitar ou criar registros manualmente. Remover exige confirmação e um salvamento. Alterar um registro confirmado o devolve à revisão antes de o texto alterado poder ser usado. Salvar e usar o perfil ativa a versão salva na próxima sessão.

O backend filtra o estado antes da recuperação. Experiência profissional e projeto pessoal preservam seus escopos distintos. Competências, aprendizado e formação não sustentam um exemplo de trabalho passado. A formação fica disponível para perguntas de trajetória acadêmica. Alertas de fundamentação, critérios determinísticos de entrega e recuperação técnica continuam usando o pipeline existente. O Answer Inspector opt-in mostra origem, categoria, ID e página quando disponível. O prompt usa somente os campos confirmados selecionados, sem o trecho bruto de origem.

## Compatibilidade e armazenamento

O editor usa um documento JSON local com os campos da versão 1 do Candidate TOML, além do estado de revisão e da proveniência. Cada sessão usa exatamente a origem indicada em **Candidate profile**. O TOML existente continua legível pelo mesmo caminho, inclusive o controle de trechos e hashes de currículos. **Copy Selected Candidate TOML** usa o leitor Python local para validar o perfil e copiar os registros. Preserva as confirmações e a marca de conteúdo fictício, mantém o arquivo original e exige uma escolha explícita para mudar a origem usada em prática.

O perfil do editor fica em `Application Support/local.interviewcopilot.practice/ProfessionalProfile`, em pasta `0700` e arquivo `0600`. A atualização é atômica e detecta alterações concorrentes. A pasta é marcada para exclusão de backups quando o sistema aceita a operação. O app guarda os registros e seus trechos. O texto integral de preview fica em memória e o PDF permanece no local de origem. Excluir um registro e salvar remove seu trecho do arquivo ativo. Arquivos do perfil gerenciado e a área CLI `professional/local/` são ignorados pelo Git.

A gravação de sessões é pausada enquanto o perfil gerenciado está selecionado, porque a resposta pode reproduzir fatos do currículo. A preferência geral de histórico permanece disponível para outras sessões. A política anterior do Candidate TOML selecionado diretamente é preservada. O app não grava o documento nem os registros como metadados do SQLite e não inclui conteúdo de arquivos privados nas mensagens de erro. O diagnóstico opt-in continua separado e sua exportação exige ação explícita.

## Validação na janela SwiftUI

Uma compilação descartável da janela de produção importou um PDF fictício de três páginas. **Import CV** abriu o fluxo real de extração e revisão com o URL do fixture fornecido pela automação. A automação abriu o editor de um registro, alterou seu título no campo nativo e confirmou o registro pelo controle SwiftUI. Para a exclusão, a automação acionou as mesmas ações do editor depois de verificar que a confirmação estava visível. O perfil salvo continha um registro confirmado, um pendente e o trecho original da página 1. O terceiro registro foi excluído.

A prática usou áudio sintético sobre filas de outbox e o Qwen 3.5 9B MLX local. O Inspector apresentou exatamente um registro incluído, com o ID confirmado, origem `cv_pdf` e página 1. O registro pendente ficou fora do contexto. O diretório isolado de histórico permaneceu ausente, mesmo com a preferência de histórico habilitada.

A execução usou uma única geração local. A instrumentação fornece o URL sintético ao importador em vez de interagir com a caixa de seleção de arquivos do macOS e aciona a confirmação de exclusão pela ação SwiftUI. [Evidência](window-validation.jsonl) · [Automação](ProfileHarness.swift) · [Compilação](build-fixture.sh)

```sh
fixture=$(mktemp -d /private/tmp/ic-cv-profile.XXXXXX)
sh evaluation/cv-profile-editor/build-fixture.sh "$fixture"
env IC_CV_DIRECTORY="$fixture" IC_CV_PROJECT="$PWD" IC_TEMPERATURE=0 \
  "$fixture/Profile Fixture.app/Contents/MacOS/InterviewCopilot"
```

## Testes

**308 testes aprovados** nas suítes regulares.

| Suíte | Aprovados |
| --- | ---: |
| Python | 251 |
| Swift App | 51 |
| Swift Capture | 6 |

Os testes usaram dados fictícios e cobriram PDFs simples, de múltiplas páginas, vazios, inválidos e protegidos, texto UTF-8, estruturação, instruções no texto, duplicatas, revisão, reabertura, exclusão, permissões, conflitos de gravação, isolamento do histórico, compatibilidade com TOML e exclusão de pendentes do grounding. O teste Swift App de áudio com Qwen controlado por opt-in ficou desativado nesta rodada. A validação da janela acima exercitou a integração real com uma única geração.

## Arquivos alterados

| Área | Arquivos |
| --- | --- |
| App | `macos-app/Sources/InterviewCopilot/Views/{PracticeView,SidebarView,ProfessionalProfileEditor}.swift` |
| Núcleo Swift | `macos-app/Sources/InterviewCopilotCore/Models/ProfessionalProfile.swift`, `Services/{CVImport,ProfessionalProfileStore,BackendDiagnostics,BackendLaunch}.swift`, `ViewModels/SessionViewModel.swift` |
| Backend | `src/interview_copilot/{main,profile_editor}.py`, `src/interview_copilot/rag/{professional,professional_grounding,answer_prompt}.py` |
| Testes | `tests/test_profile_editor.py`, `macos-app/Tests/InterviewCopilotCoreTests/{ProfessionalProfileTests,SessionTests}.swift` |
| Documentação e avaliação | `README.md`, `.gitignore`, `evaluation/cv-profile-editor/` |

## Limitações restantes

Layouts em colunas, cabeçalhos incomuns e blocos sem separação clara dependem de correção manual. O parser não classifica senioridade ou resultados implícitos. A correspondência de duplicatas compara campos textuais e requer revisão para paráfrases. A confirmação expressa a revisão do usuário, sem comprovação independente do conteúdo ou das alterações em relação ao trecho. A exclusão se aplica ao arquivo ativo do app. Cópias externas e snapshots podem reter versões anteriores. A extração aceita PDFs de até 100 páginas e 32 MiB e até 512 KiB de texto. O perfil salvo aceita até 1 MiB.
