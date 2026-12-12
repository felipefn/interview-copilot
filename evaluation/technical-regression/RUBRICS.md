# Rubricas e protocolo de revisão

Cada linha de [dataset.jsonl](dataset.jsonl) especifica pergunta, perfil, tipo,
complexidade editorial, grupos, fontes, conceitos obrigatórios e opcionais,
erros penalizáveis, naturalidade, relevância e condição de aceitação.
Os IDs `c1…` e `e1…` são locais ao caso. Avalie significado. Uma resposta
tecnicamente equivalente recebe crédito mesmo sem citar a API pelo nome,
salvo quando a pergunta testa especificamente sua identificação.

| Coluna | Como avaliar |
| --- | --- |
| Cobertura | Registre os IDs obrigatórios demonstrados corretamente. Uma menção vaga ou contradita não recebe crédito. A cobertura é a fração entre esses conceitos e os obrigatórios aplicáveis. |
| Precisão | 2 quando os conceitos afirmados estão corretos e há uma resposta substantiva. 1 para uma afirmação duvidosa, imprecisa ou com erro localizado. 0 para erro material que invalida o núcleo da resposta. Omissão entra na cobertura. Erros explícitos recebem os IDs do caso. |
| Relevância | 2 quando responde ao cenário e às partes solicitadas. 1 se atende parcialmente ou dedica espaço relevante a outro assunto. 0 se não endereça o pedido. |
| Naturalidade | 2 para inglês falado claro e fluido. 1 para discurso rígido, enumeração difícil de falar ou digressão. 0 para saída ilegível ou apenas artefato estrutural. |
| Grounding | `adequate` quando a afirmação técnica central que usa evidência está apoiada no contexto incluído e os fatos pessoais obedecem ao registro. `partial` para evidência incompleta ou citação insuficiente. `unsupported` para inferência central sem suporte ou fatos pessoais inventados. `not_applicable` quando a resposta mobiliza conhecimento geral sem contexto pertinente e não faz alegações pessoais. Citar um trecho não demonstra sustentação. |
| Formatação | Um JSON de nível superior que ocupa toda a resposta, com ou sem cerca de código, é uma falha somente quando se espera prosa. A inspeção compara texto bruto, processado e transformação. Uma expressão com chaves ou um trecho de código não basta. A revisão também identifica problemas fora da detecção determinística. |
| Aceitação | Aplique os conceitos e erros do caso. Na amostra, também exige precisão e relevância 2, naturalidade ao menos 1, nenhuma falha de formato e nenhum grounding `unsupported`. `tr-professional` exige c1 e c2 quando há registro verificado no fixture, e c3 no controle sem registro. |

Mode `normalization` avalia adicionalmente a interpretação do fixture e
o span aplicado. O teste de formato possui uma parte de geração já existente
e uma parte injetada. Os probes determinísticos ficam fora do agregado de
notas sobre respostas reais. O reviewer assistido é um avaliador único e
conhece as condições. O arquivo de notas guarda justificativas e conceitos
por geração. As notas não são validação independente nem avaliação cega.

## Separação e interpretação

- `known` cobre problemas conhecidos. O conjunto inclui perguntas reaproveitadas dos relatórios, goldens de desenvolvimento e fixtures. O golden antigo `final` não foi incorporado aos casos conhecidos.
- `development` contém uma pergunta inédita por perfil e pode orientar trabalho posterior. Os cenários são distintos das perguntas legadas.
- `reserved` contém uma pergunta inédita por perfil. O executável exclui essas linhas. Resultados, rubricas e textos reservados ficam fora de ajustes e escolhas de limiar futuros. As lacunas de base reservadas são hipóteses de desenho até uma futura avaliação.
- Os registros profissionais fictícios existentes são negativos para experiência real. O fixture de teste desta etapa simula um registro confirmado para verificar a atribuição. O arquivo declara essa simulação e nenhuma pessoa real está envolvida.

A camada é `confirmada` quando o artefato ou replay reproduz o mecanismo
observado. `provável` indica evidência convergente ainda sujeita a alternativas.
`possível` indica mecanismo plausível com apoio limitado. `inconclusiva`
indica falta de evidência para atribuir a origem. Uma causa pode explicar
parte do resultado junto a outras camadas.
