# Privacy Hardening & Backend Diagnostics

11 de dezembro de 2026 · macOS 26.7.3 · SQLite 3.51.0 do sistema

A revisão partiu dos relatórios de estabilidade e lifecycle. O primeiro encontrou texto no rollback journal após uma queda e registrou que o Check Backend podia aceitar um TOML inválido, deixar de conferir a fonte selecionada e omitir o modelo de embeddings. O segundo confirmou a recuperação de sessões interrompidas e a sanitização dos erros de geração. [Estabilidade](../stability/REPORT.md) · [Lifecycle](../lifecycle-reliability/REPORT.md)

## SQLite e gerenciamento dos dados

- Mantido o rollback journal em modo `DELETE` com `synchronous=FULL`, transações e chaves estrangeiras com cascata. O app serializa gravações no actor e usa um lock para impedir que outra instância recupere uma sessão ainda em gravação. WAL favoreceria leitores simultâneos, mas acrescentaria um arquivo de páginas que pode reter dados até checkpoint e limpeza. `MEMORY` e `OFF` para o journal reduziriam o suporte a recuperação após queda. [PRAGMAs do SQLite](https://www.sqlite.org/pragma.html) · [WAL](https://sqlite.org/wal.html)
- A abertura agora verifica o retorno efetivo de `journal_mode` e `secure_delete=ON`, usa `temp_store=MEMORY` e pede a exclusão do diretório do Time Machine antes de criar o banco. `secure_delete` sobrescreve os registros removidos nas páginas do SQLite. A exclusão continua transacional e evita reescrever o banco inteiro com `VACUUM`. [PRAGMAs do SQLite](https://www.sqlite.org/pragma.html)
- O banco, o lock e os auxiliares existentes são validados como arquivos regulares do usuário, com um único link e permissões `0600`, no diretório `0700`. Um auxiliar que seja um link simbólico impede a abertura sem alterar o destino do link. A migração de um WAL legado fica a cargo do SQLite. Outro gravador pode bloquear a conversão, que pode ser repetida depois que o gravador sair. Nesta versão do SQLite do macOS, o `-shm` pode permanecer após a conversão. Ele contém o índice compartilhado, com acesso restrito, e os marcadores de conteúdo do teste estavam ausentes dele. [Formato WAL e SHM](https://www.sqlite.org/walformat.html)
- Um journal quente é recuperado pelo SQLite antes da leitura. Um journal frio com cabeçalho zerado pode conter texto embora não precise de rollback. A abertura agora usa um commit do SQLite que preserva a versão do schema para remover esse journal quando ele sobra após a leitura, inclusive sem sessões para recuperar. O app não apaga journals de recuperação diretamente. [Recuperação do SQLite](https://www.sqlite.org/lockingv3.html)
- O histórico começa desativado. A opção **Save local session history** pode ser alterada entre práticas. Depois de desativada, o app deixa de gravar novas sessões e mantém a consulta aos registros anteriores. Em **History**, **Delete…** e **Delete All…** pedem confirmação. A exclusão coletiva vale para todas as sessões, inclusive as que o filtro atual oculta. Após excluir a seleção, a interface limpa o detalhe correspondente. [Guia do histórico](../../docs/local-session-history.md)

## Resultados com dados fictícios

| Cenário | Evidência |
| --- | --- |
| Histórico desligado e opt-out | O app processou perguntas e respostas fictícias sem criar banco com o padrão desligado. Com o banco já criado, outra sessão após opt-out deixou seu conteúdo byte a byte igual. |
| Exclusão individual | Marcadores nas perguntas, interpretações, respostas de 40 KB e feedback estavam presentes antes da exclusão e não apareceram nos arquivos SQLite controlados pelo app após o commit. A outra sessão preservou seu conteúdo e feedback. |
| Exclusão coletiva | As tabelas de sessões, perguntas e gerações ficaram vazias. Os marcadores anteriores e os auxiliares de journal, WAL e SHM estavam ausentes no banco de teste em modo DELETE. Configuração, currículo e base técnica fictícios em arquivos vizinhos foram preservados. Uma nova sessão foi gravada com sucesso. |
| Queda com journal quente e frio | Antes do encerramento forçado do subprocesso SQLite, ambos os journals tinham texto fictício e modo `0600`. Os journals ainda continham o marcador após `SIGKILL`. O store de produção reabriu os bancos, preservou os dados confirmados, descartou a alteração incompleta e removeu os journals. A sessão sem encerramento e sua geração parcial passaram a interrompidas. |
| WAL legado com gravador concorrente | O marcador confirmado estava no WAL e não apareceu no SHM nem no banco principal antes da recuperação. O store apertou as permissões do WAL, SHM e lock e recusou a abertura enquanto o gravador mantinha a transação. Após a queda, o SQLite preservou a alteração confirmada e retirou o WAL. A exclusão posterior removeu o marcador do banco. |
| Integridade | `PRAGMA integrity_check` retornou `ok` e `PRAGMA foreign_key_check` retornou zero violações após recuperação e exclusões. Gravações concorrentes pelo actor foram serializadas. O store rejeitou exclusão de sessão ativa, exclusão coletiva com sessão ativa e uma segunda instância enquanto o primeiro store detinha o lock. |

A interrupção foi injetada em um subprocesso SQLite sobre o schema do app, com abertura e recuperação pelo store de produção. Os testes usaram diretórios temporários. O histórico real e os artefatos das avaliações anteriores foram preservados. Os quatro hashes registrados na avaliação de transcrição controlada também conferiram. [Manifesto de hashes](../controlled-transcription/previous-artifacts.sha256)

## Check Backend

| Componente | Evidência e alcance |
| --- | --- |
| Projeto | Confere o diretório e os arquivos esperados, depois roda os parsers de configuração e perfis usados pelo Python. |
| Python ou uv | Confere o executável e roda uma sondagem curta com o launcher escolhido. A sondagem com uv usa o ambiente instalado, em modo offline e sem sincronizar dependências. A execução foi confirmada tanto pelo Python do projeto quanto pelo uv. |
| Swift Capture | Confere o executável e roda um comando de descoberta. |
| LM Studio | Consulta o catálogo da API escolhida via loopback HTTP. Distingue falha de conexão, autenticação recusada, erro HTTP e catálogo inválido. |
| Geração | A API nativa distingue modelos carregados, baixados e ausentes. A API OpenAI-compatible confirma a presença no catálogo, que pode listar modelos descarregados. |
| Embeddings | Usa a estratégia real do backend e o identificador configurado por `IC_EMBEDDING_MODEL` ou seu padrão. Aplica-se a hybrid e semantic. Mobile e AI usam BM25 por padrão. BM25 e sessões sem retrieval técnico marcam o item como não aplicável. Se o provedor de embeddings estiver indisponível durante a sessão, o pipeline pode recorrer a BM25. |
| Candidate TOML e descrição da vaga | São opcionais. Quando selecionados, o TOML passa pelo parser de produção, incluindo registros confirmados e referências ao currículo. A descrição é lida como UTF-8. Uma vaga selecionada sem candidato recebe a indicação para selecionar o TOML ou limpar a vaga. |
| Fonte de áudio | Para System Audio, consulta o dispositivo de saída padrão. Para aplicativo ou processo específico, consulta a presença no Core Audio. A descoberta tem resultado próprio e não testa o tap, os buffers nem a permissão de gravação. |

A sondagem roda fora da fila principal, com limites de tempo para processos e HTTP. Cada item informa o que foi encontrado ou testado e indica uma ação em caso de falha. A consulta do LM Studio faz apenas um GET ao catálogo. Em uma execução do fluxo completo, o servidor local respondeu, Qwen 9B e o modelo de embeddings apareceram baixados e descarregados, os arquivos profissionais fictícios passaram e o dispositivo de saída padrão foi encontrado. O perfil AI ficou em BM25 e o perfil Hybrid solicitou embeddings somente com RAG habilitado. Uma fonte de aplicativo fictícia foi reportada como ausente. [Catálogo nativo](https://lmstudio.ai/docs/developer/rest/list) · [Catálogo OpenAI-compatible](https://lmstudio.ai/docs/developer/openai-compat/models)

A chave é enviada apenas ao catálogo HTTP no loopback. Redirecionamentos são recusados e a chave herdada é retirada do ambiente dos subprocessos. O Check Backend descarta stderr, respostas de erro HTTP, exceções de parsing e texto livre dos processos. As mensagens exibidas usam estados e códigos fixos. Os testes com marcadores fictícios confirmaram que a saída não continha credenciais, texto profissional nem caminhos privados. O diagnóstico não recebe perguntas ou respostas de sessão.

## Limites

- `secure_delete` e os testes de marcadores cobrem os arquivos lógicos sob controle do app. Durante uma transação ou entre uma queda e a próxima abertura bem-sucedida, o journal pode guardar páginas com texto. O banco é protegido por permissões locais e não é criptografado pelo app. Blocos APFS, snapshots, backups e arquivos exportados estão fora do alcance da exclusão. A marcação para exclusão do Time Machine não alcança cópias existentes ou externas.
- O catálogo não comprova inferência nem garante que um modelo listado possa ser carregado. A API compatível também não confirma o tipo do modelo. O Check Backend não chama as rotas de geração ou embeddings, não carrega modelos e não solicita captura. A descoberta de áudio é momentânea.
- O teste opt-in de áudio real e inferência `qwen9BPracticeWithSystemAudio` ficou desabilitado. O modelo estava descarregado e a verificação foi conduzida sem abrir uma sessão de captura ou carregar o modelo.
- A confirmação da exclusão foi revisada no SwiftUI, incluindo os rótulos de acessibilidade, e a operação coletiva foi exercitada pelo store. A automação da janela descartável não conseguiu acionar o diálogo. A confirmação por clique fica sem validação de ponta a ponta nesta execução.

## Arquivos alterados

- `macos-app/Sources/InterviewCopilotCore/Services/HistoryDatabase.swift` e `SessionHistoryStore.swift` para permissões, pragmas e recuperação.
- `macos-app/Sources/InterviewCopilotCore/Services/BackendDiagnostics.swift`, `BackendLaunch.swift` e `DiagnosticCommand.swift` para os resultados, a resolução compartilhada de caminhos e as sondagens com tempo limitado.
- `macos-app/Sources/InterviewCopilot/Views/HistoryView.swift` e `SidebarView.swift` para exclusão e resultados na interface existente.
- `src/interview_copilot/main.py` e `diagnostics.py` para a validação pelo backend. `swift-capture/Sources/swift-capture/AudioSource.swift` e `SwiftCapture.swift` para descoberta da fonte selecionada.
- `tests/test_backend_diagnostics.py` e `macos-app/Tests/InterviewCopilotCoreTests/{BackendDiagnosticsTests,HistoryTests,SessionTests}.swift` para regressões.
- `docs/local-session-history.md`, `macos-app/README.md` e este relatório para os procedimentos e resultados.

## Testes

| Suíte | Aprovados |
| --- | ---: |
| Python | 203 |
| Swift App | 40 |
| Swift Capture | 6 |
| **Total** | **249** |

A suíte Swift App registrou 41 testes, com o opt-in ignorado. O teste parametrizado de recuperação exercitou dois cenários de interrupção e foi contado uma vez.

```bash
.venv/bin/python -m unittest discover -s tests
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer swift test --package-path macos-app
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer swift test --package-path swift-capture
```
