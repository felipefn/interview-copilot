# Histórico local de sessões e feedback

## Usar o histórico

1. Na barra lateral, abra **Privacy**, ative **Save local session history**
   e confirme **Allow Local History**. O consentimento vale para as próximas
   sessões até desativar a opção ou restaurar as preferências.
2. Inicie uma sessão, solicite sugestões e finalize com **Stop Practice Session**.
   É possível usar **Demo backend** para experimentar o histórico sem áudio real.
3. Abra **History** na barra de ferramentas. Selecione uma sessão ou filtre por
   pergunta original ou interpretada, perfil, modelo e intervalo de datas.
   A mediana usa a latência ponta a ponta das gerações concluídas que reportaram
   essa medida. A contagem de perguntas inclui as detectadas sem resposta.
4. Use **Rate Answer…** para selecionar notas independentes de 1 a 5 em
   precisão técnica, naturalidade oral, relevância e completude. É possível
   acrescentar observações e editar uma avaliação posteriormente.
5. Selecione **Export…**, escolha **Markdown** ou **JSON Lines**, decida se
   deseja anonimizar os metadados e use **Choose Location…**. O arquivo
   contém a sessão inteira, mesmo quando a lista foi filtrada por pergunta.

Na tela **History**, **Delete…** exclui a sessão selecionada e
**Delete All…** exclui todas as sessões salvas, inclusive as que estiverem
fora do filtro. As duas opções pedem confirmação e ficam disponíveis entre
sessões de prática. O histórico começa desativado. Desative **Save local
session history** entre sessões para impedir novas gravações. As sessões
salvas continuam disponíveis para consulta e exclusão.

## Armazenamento

O SQLite do macOS é a única dependência de armazenamento. O SwiftUI mantém
um actor para o banco, e o gravador enfileira atualizações sem esperar por I/O
ao renderizar tokens. O banco é criado quando uma sessão com histórico
habilitado começa. O caminho padrão é
`~/Library/Application Support/local.interviewcopilot.practice/History/sessions.sqlite3`.
O diretório usa permissões `0700`. O banco, o arquivo de bloqueio e os
arquivos auxiliares usam `0600`. O app solicita a exclusão do diretório do
Time Machine e mantém o histórico local.

O schema SQLite v1 usa as seguintes tabelas.

| Tabela | Chaves e conteúdo |
|---|---|
| `sessions` | `id`, início, fim, última atividade, perfil, modelo configurado e efetivo, estilo, estratégia configurada e estado |
| `questions` | `session_id` e `id`, pergunta original e tipo detectado, quando disponível |
| `generations` | `session_id` e `id`, chave da pergunta, texto interpretado para pesquisa e payload JSON tipado com estado, origem, intenções, resposta, fontes técnicas, métricas e avaliação humana opcional |

O SQLite usa transações, chaves estrangeiras com exclusão em cascata e
`secure_delete`, que sobrescreve os registros excluídos nas páginas do banco.
O modo `DELETE` remove o rollback journal após a confirmação de uma transação.
Após uma queda, o journal pode conter texto até a próxima abertura bem-sucedida,
quando o SQLite recupera o banco e descarta o arquivo de rollback. Excluir
sessões no app não garante exclusão forense de blocos APFS, snapshots,
backups ou cópias exportadas.
Um bloqueio local impede duas instâncias do app de tratar a
mesma sessão como interrompida enquanto uma delas continua gravando.
O gravador escreve nos marcos da sessão e da geração, salva o texto em curso
aproximadamente a cada segundo e sinaliza atividade ociosa a cada dez
segundos. Ao reabrir o banco, sessões sem encerramento e suas gerações
inacabadas são marcadas como interrompidas na última atividade salva.
Uma interrupção abrupta pode perder o trecho emitido após o último checkpoint.

Apenas o texto das perguntas detectadas ou enviadas para geração é
preservado. O histórico não inclui áudio, transcrição contínua, arquivos ou
caminhos de currículo e descrição da vaga, credenciais ou mensagens de
diagnóstico. Uma resposta ou observação ainda pode mencionar dados pessoais.

## Formatos de exportação

Markdown apresenta a sessão, as perguntas, cada tentativa, as fontes, os
tempos e as notas para revisão. JSONL v1 usa uma linha `session` e uma linha
`question` por pergunta, com as tentativas em `payload.generations`. Cada
linha contém `version`, `type`, `anonymized` e `payload`. Notas ausentes e
tempos indisponíveis são omitidos.

A opção anonimizada remove IDs internos, IDs de chunks e datas absolutas.
Preserva a duração, os metadados das fontes, as indicações de uso e citação,
as perguntas, respostas, métricas e avaliações. Revise o texto livre antes
de compartilhar, inclusive no arquivo anonimizado. Exporte para uma pasta
local se quiser evitar a sincronização configurada pelo sistema. O app
não ingere os arquivos exportados na base de conhecimento ou nos benchmarks.
