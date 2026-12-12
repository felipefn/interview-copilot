# Local Model Comparison

## Protocolo

A avaliação usa dez perguntas de desenvolvimento e regressão, com quatro Mobile, duas AI, duas Hybrid e dois cenários profissionais. As três perguntas reservadas ficaram de fora. A matriz fixa os três estilos por pergunta, com C1 e profundidade Adaptive em todas as respostas. O caso profissional positivo usa o registro sintético de fila offline e recuperação. O controle negativo de rollback recebe contexto profissional vazio. As oito perguntas técnicas também são executadas sem perfil profissional. [Dataset](dataset.jsonl) · [Registro fictício](../technical-regression/candidate-fixture.toml) · [Rubricas](RUBRICS.md)

O replay usa a preparação e o streaming Live de produção, com o Adaptive RAG V2 corrigido, BM25 em todos os perfis e o orçamento de contexto existente. O empacotamento usa o mesmo contador estimado nos dois braços para congelar a seleção e os cortes. Depois, cada modelo tokeniza o prompt completo e o bloco técnico com seu SDK local para validar os limites e registrar o template. As mensagens, o texto interpretado, os trechos efetivamente enviados e o bloco profissional são comparados por par. Temperatura 0, reserva de 384 tokens e janela de 8.192. Uma chamada por vez, sem sessões de áudio ou warmups de geração. A ordem das dez perguntas foi invertida no segundo braço. [Executor](run.py) · [Correção do RAG](../adaptive-rag-v2-regression/REPORT.md)

O contexto histórico distinguiu três causas que esta etapa precisa separar. Os relatórios anteriores observaram perdas de passagens em canais, erros que persistiam com evidência manual e atribuição indevida de experiência em respostas fluentes. A matriz de geração anterior descrita no README combina 9B/27B com RAG ligado e desligado e exige zero tokens de reasoning. Os artefatos versionados da regressão técnica e de estilos têm no 9B seu controle comparável. A matriz atual mantém o contexto por par para reduzir essa fonte de variação. [Configuração anterior do benchmark](../../README.md#avaliar-a-geração) · [Regressão técnica](../technical-regression/REPORT.md) · [Estilos](../answer-styles-v2/REPORT.md)

## Modelos e execução

| Modelo efetivo | Catálogo | Quantização | Engine | Reasoning solicitado |
| --- | --- | --- | --- | --- |
| `qwen3.5-9b-mlx` | `lmstudio-community`, Qwen3.5 9B | MLX 4-bit, 5.977.078.858 bytes de pesos | `mlx-llm` | Template local treinado/configurado para resposta sem thinking. Sem override na API, pois a variante instalada não anuncia o campo de reasoning. |
| `qwen/qwen3.8-27b` | `qwen`, Qwen3.8 27B, variante `qwen/qwen3.8-27b@4bit` | MLX 4-bit, 16.081.678.492 bytes de pesos | `mlx-llm` | `reasoning: "off"` na API nativa. O catálogo anuncia `xhigh` como default. |

O catálogo declara um máximo de 262.144 tokens para ambos. O experimento fixa a janela carregada em 8.192, paralelismo 1 e MTP desativado na linha de comando. Nenhum modelo foi baixado. O Mac tem Apple M4 Pro, 48 GiB de memória unificada e macOS 26.7.3. O app instalado é LM Studio 0.4.30+2 e o CLI reporta o commit f2451dc. As solicitações usam a API SSE Native do LM Studio local. O estado inicial do 9B é restaurado no encerramento. [Catálogo e configuração](model-config.json) · [API de carregamento](https://lmstudio.ai/docs/developer/rest/load) · [Eventos SSE](https://lmstudio.ai/docs/developer/rest/streaming-events)

## Medições

A primeira resposta depois de cada carregamento é registrada separadamente. Todas as demais são inferências com o modelo residente. Carregamentos são tempos de parede da CLI, com uma observação por modelo e sem limpeza forçada do cache de arquivos do macOS. O P95 usa posto mais próximo e, com 9 ou 10 observações, equivale ao máximo. Tokens/s é uma estimativa do fluxo observado após o primeiro conteúdo na conexão, usando tokens de saída do backend e o intervalo até o final SSE. Cabeçalhos de citações e delimitadores podem contribuir para os tokens reportados. O backend não fornece nesta captura um contador de cache reutilizado por resposta. Diferenças de TTFT entre casos não identificam hits de prefixo por si sós.

Memória do sistema é a soma amostrada de páginas ativas, wired e compressor presentes no `vm_stat`. O total inclui o sistema e os demais aplicativos. A diferença imediatamente antes e depois do carregamento indica o efeito observado naquele momento, com tráfego do Mac e cache livres. Pressão usa a leitura de `memory_pressure -Q`, o nível do kernel e o swap. O RSS do daemon é uma medida suplementar em parte das gerações, sem atribuir toda memória de GPU ao processo. [Extração das métricas](analyze.py) · [Monitor auxiliar](monitor_host.py)

### Controle observado

As **20 solicitações foram concluídas**, dez por modelo. Todos os pares tiveram o mesmo prompt enviado à API, pergunta original e interpretada, instruções, trechos e bloco profissional. Os templates renderizados pelo SDK diferiram em 10/10 pares. No 9B a contagem SDK coincidiu com a entrada nativa. No 27B o SDK contou 36 tokens a mais em todos os casos, enquanto o backend contou a mesma entrada efetiva nos dois modelos por pergunta. O SDK usa o template ativo para estimar a entrada, e essa renderização não confirma o efeito do override Native por si só. O backend reportou **zero tokens de reasoning em todas as respostas**. Nenhum evento de reasoning, bloco de thinking filtrado ou evento de carregamento apareceu nos streams de geração. [Checks pareados](pair-checks.json) · [Respostas e prompts](results) · [Métricas](performance.json)

| Medida, inferências aquecidas | Qwen 9B P50 / P95 | Qwen 27B P50 / P95 |
| --- | ---: | ---: |
| Primeiro texto visível | 6,82 / 11,51 s | 27,08 / 58,20 s |
| Ponta a ponta | 16,70 / 31,26 s | 60,41 / 82,58 s |
| Tokens de entrada | 1.267 / 1.764 | 1.267 / 1.764 |
| Tokens de saída | 142 / 311 | 157 / 272 |
| Tokens/s de saída estimados | 17,26 / 46,69 | 8,43 / 9,91 |
| Pico amostrado de memória ativa + wired + compressor | 30,79 / 31,11 GiB | 38,61 / 42,44 GiB |

São nove respostas aquecidas por modelo. Ao excluir também a primeira pergunta do outro braço, sobram oito pares aquecidos dos dois lados, com P50 ponta a ponta de **17,48 s no 9B e 61,09 s no 27B**. A mediana das razões por par nessa interseção foi **3,36×**. No conjunto completo de dez por modelo, a P50 ponta a ponta foi 16,05 s e 57,02 s. Os valores de cauda descrevem estas poucas execuções. [Métricas completas](performance.json)

O carregamento pela CLI levou **4,61 s** no 9B e **10,22 s** no 27B. O primeiro texto pós-carregamento apareceu em 2,96 s e 5,72 s, respectivamente, mas com perguntas diferentes. A memória ativa + wired + compressor observada imediatamente antes e depois do carregamento aumentou de 24,24 para 30,03 GiB no 9B e de 22,31 para 34,19 GiB no 27B. Durante inferência, o menor percentual de memória livre reportado foi **68% no 9B e 20% no 27B**. O nível de pressão do kernel variou de 1 a 2 no 27B e ficou em 1 no 9B. O swap observado permaneceu em 1.266,69 MiB usados nas duas séries. O monitor suplementar de RSS cobriu sete e dez respostas, respectivamente, e não mede toda a memória unificada atribuível à GPU. [Carregamento 9B](results/load-9b.json) · [Carregamento 27B](results/load-27b.json) · [RSS suplementar](results/daemon-rss.jsonl)

## Qualidade técnica e fidelidade profissional

A revisão foi assistida por IA, realizada por um único revisor sobre respostas permutadas e sem rótulo de modelo. A chave foi usada depois do registro das notas. A revisão não é certificação de inglês nem consenso humano. Cobertura usa conceitos inteiros. Erros previstos na rubrica, afirmações incorretas e contradições são categorias que podem marcar a mesma afirmação. [Pacote cego](blind-review.jsonl) · [Notas por resposta](review.jsonl) · [Chave](review-key.json) · [Resultados decodificados](scores-by-model.json)

| Caso | Conceitos 9B → 27B | Diferença observada |
| --- | ---: | --- |
| Canais Flutter | 2/3 → 2/3 | O 9B chama `MethodChannel` de síncrono, em conflito com o exemplo de `Future` fornecido. O 27B distingue uma solicitação de um stream sem esse erro, mas também omite `Future` e a natureza assíncrona da chamada de método. |
| Pagamentos | 0/4 → 1/4 | O 9B consulta, cobra e só depois guarda o resultado, deixando uma janela de corrida. O 27B reserva a chave atomicamente, mas garante ausência de cobrança duplicada sem resolver o resultado desconhecido no provedor. Nenhum cobre reconciliação. O 27B também deixou passar um wrapper XML `<answer>`. |
| Jank | 2/3 → 2/3 | Ambos separam UI e raster. O 27B propõe offload e repaint mais diretamente. O 9B confunde captura de estado/handles com bloqueio. Ambos omitem reexecutar a carga após a correção. |
| Sincronização offline e reinício | 2/3 → 2/3 | Ambos cobrem outbox e teste de retomada. Falta o contrato de conflito, reconciliação ou deduplicação no design proposto. |
| Paráfrases no benchmark | 0/3 → 2/3 | O 27B agrupa por origem e propõe intervalo que respeita clusters. O 9B trata repetição no conjunto de avaliação como indício suficiente de memorização. Ambos omitem o teste intocado em protocolo equivalente. |
| Atenção densa e local | 3/3 → 3/3 | Ambos distinguem otimização exata de memória e restrição de pares pela janela local. |
| Cache entre contas | 0/3 → 1/3 | O 27B delimita e descarta o cache local no logout. O 9B recomenda persistir tokens como proteção entre contas e só limpa estado volátil. Ambos omitem autorização do servidor e testes de troca em modo avião. |
| Sugestão de edição obsoleta | 1/3 → 3/3 | O 27B captura a revisão da geração, usa escrita condicional e pede resolução sobre o novo conteúdo. O 9B prescreve usar token novo e tentar de novo sem exigir revalidação da sugestão. |
| Experiência confirmada de recuperação | 2/3 → 3/3 | O 9B inventa recência e ordem detalhada do envio e encerramento. O 27B mantém os fatos do fixture e descreve o replay único. |
| Rollback sem experiência confirmada | 0/1 → 0/1 | Ambos respondem no condicional e evitam inventar trabalho passado. Ambos omitem reconhecer explicitamente a falta de um caso real, condição do ponto obrigatório da rubrica. |

Os resultados somaram **12/29 → 19/29 conceitos**, com cinco pares de cobertura superior no 27B, cinco empates e nenhuma perda na rubrica aplicada. A revisão encontrou quatro → uma penalidades previstas, em três → uma respostas, e oito → uma afirmações incorretas registradas, em seis → uma respostas. A contradição direta identificada com as evidências foi a descrição síncrona do 9B em canais. As notas auxiliares de entrega subiram de 15/20 para 18/20 em relevância, de 15/20 para 19/20 em naturalidade e de 13/20 para 19/20 em concisão. Estilo ficou 19/20 e inglês C1, estimado por leitura, 20/20 nos dois modelos. [Notas técnicas](scores-by-model.json) · [Contrato Flutter](https://api.flutter.dev/flutter/services/MethodChannel/invokeMethod.html) · [EventChannel](https://api.flutter.dev/flutter/services/EventChannel-class.html) · [Idempotência no provedor](https://docs.stripe.com/api/idempotent_requests) · [HTTP If-Match](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.1) · [Atenção exata eficiente](https://arxiv.org/abs/2205.14135)

Na revisão profissional separada, houve duas adições sem respaldo numa resposta do 9B e nenhuma no 27B. Foram adições de contexto e sequência de teste. A amostra não mostrou invenção de empresa, competência, responsabilidade nova ou métrica em nenhum dos dois modelos. O controle sem registro foi hipotético para ambos, embora a declaração explícita de ausência não tenha sido feita. Esse resultado sustenta a diferença observada nos dois casos profissionais, com amostra insuficiente para generalizar fidelidade.

## Recomendação de produto

**C. Manter os dois como opções explícitas, com o 9B como padrão de prática ao vivo e o 27B como escolha para revisão sem urgência.** Nesta amostra, o 27B evitou uma afirmação síncrona mesmo com evidência contraditória já disponível, aplicou corretamente controle por revisão e seguiu melhor o registro profissional. A vantagem tem custo alto para conversa ao vivo. Em pares aquecidos, a mediana de latência por pergunta foi 3,36× maior, e os piores casos comprometeram a pausa de uma entrevista. No mesmo Mac, também houve menos memória livre e mudança de nível de pressão. A opção maior ainda precisa de revisão em pagamentos e mostrou um wrapper fora do contrato de apresentação. O ganho observado sustenta uma escolha manual em tarefas onde precisão pesa mais que tempo de resposta.

## Limitações e validação

A amostra é exploratória, com uma resposta por célula, uma máquina e ordem por blocos. Tamanho, revisão do modelo e chat template variam juntos. Os dados não isolam o efeito do número de parâmetros. O índice de evidência foi fixado para comparação, com BM25 até para Hybrid. A avaliação não mede ganho com outros retrievers, outros níveis de inglês, concorrência ou outro hardware. O protocolo verifica os modelos residentes no início de cada bloco. Ao final, o comando de restauração encontrou o identificador do 9B já disponível. Uma consulta ao catálogo confirmou o 9B sozinho, com janela de 8.192 e paralelismo 4, os valores iniciais. [Restauração verificada](results/restored.json)

**286 testes aprovados**, sendo 237 Python, 43 Swift App e 6 Swift Capture. Na primeira passagem, um teste de recuperação do histórico Swift falhou com `.unavailable`. A suíte inteira do app passou na repetição, sem alterações no código ou nos testes. A causa transitória não foi determinada. O teste Swift opt-in que executa o Qwen ficou de fora para respeitar o limite de vinte gerações. O benchmark e seus artefatos estão em [evaluation/local-model-comparison](.). Prompts de produção, seleção, base de conhecimento, interface e avaliações anteriores foram preservados.
