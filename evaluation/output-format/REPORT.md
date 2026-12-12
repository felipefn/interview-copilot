# Output Format Reliability

O CLI e o Live agora compartilham um filtro que extrai a resposta textual de um objeto JSON com a única propriedade `answer`. Ele também reconhece o objeto dentro de um bloco Markdown identificado como JSON. A validação acontece antes de publicar qualquer parte do wrapper. Prosa, listas e exemplos técnicos seguem o fluxo incremental assim que o prefixo permite identificar o formato. A regressão anterior confirmou a exposição do wrapper por injeção controlada, sem reproduzir espontaneamente o incidente manual. [Regressão técnica](../technical-regression/REPORT.md)

## Solução

- O filtro inspeciona no máximo 1.024 caracteres iniciais para distinguir um possível wrapper. Confirmada a presença da chave inicial `"answer"`, retém até 65.536 caracteres para validar o documento inteiro com o decodificador JSON da biblioteca padrão. Retira a estrutura externa e preserva o texto decodificado, incluindo aspas, barras, indentação, linhas em branco e caracteres Unicode. A conclusão normal do stream é a condição para liberar o texto. [Normalizador](../../src/interview_copilot/rag/answer_output.py)
- Um array, um objeto com outras propriedades, uma propriedade `answer` de tipo diferente de string ou um documento que combina JSON válido com prosa seguem como conteúdo comum. Perguntas que solicitam explicitamente JSON, payload ou configuração desativam a extração para aquela resposta, inclusive para um exemplo cujo único campo seja `answer`. O reconhecimento do pedido é textual. A sintaxe Markdown dos três estilos de resposta segue a mesma. [Normalizador](../../src/interview_copilot/rag/answer_output.py) · [Testes de formato](../../tests/test_answer_output.py)
- A extração trata a linha de citações externa ao wrapper separadamente do conteúdo da string. O Answer Inspector diferencia a saída bruta, o texto publicado e as transformações. Em cancelamentos e falhas, a saída bruta parcial fica disponível no Inspector quando habilitado. Chaves literais e chaves que reaparecem após decodificar escapes JSON são redigidas nos diagnósticos. O relatório comum do CLI, o protocolo do Live e a persistência recebem texto normalizado. [Metadados de citação](../../src/interview_copilot/rag/answer_prompt.py) · [Inspector](../../src/interview_copilot/rag/inspection.py)
- O ViewModel usa o mesmo delta para a resposta e o gravador de histórico. A cópia no modo prática usa a resposta do ViewModel. A cópia no histórico e as exportações Markdown e JSON Lines usam o texto persistido. Um teste Swift compara exatamente o conteúdo de múltiplas linhas na tela, no SQLite e no JSONL. Também confirma que a saída bruta do Inspector fica fora das duas exportações de sessão. [ViewModel](../../macos-app/Sources/InterviewCopilotCore/ViewModels/SessionViewModel.swift) · [Cópia ao praticar](../../macos-app/Sources/InterviewCopilot/Views/PracticeView.swift) · [Cópia no histórico](../../macos-app/Sources/InterviewCopilot/Views/HistoryView.swift) · [Teste Swift](../../macos-app/Tests/InterviewCopilotCoreTests/SessionTests.swift)

## Exemplos e interrupções

| Saída recebida do modelo | Resultado |
| --- | --- |
| `{"answer":"Use an index."}` com espaços e linhas em branco nas extremidades | `Use an index.` |
| Objeto `{"answer":"First line.\n- Keep \"quotes\"."}` em bloco Markdown JSON | Duas linhas. A segunda começa com `- Keep "quotes".` |
| `{"answer":"ok","status":200}` ou `{"answer":42}` | O objeto é preservado. |
| `{"answer":"ok"}` como exemplo de resposta solicitado em JSON | O objeto é preservado. |
| `return {"answer": "example"}` em um bloco Python | A instrução e o bloco são preservados. |
| `{"answer":"partial` com fim normal do transporte | A geração falha com `answer_invalid_format`. Nenhum fragmento do wrapper chega à resposta. |
| Wrapper ainda retido quando o usuário cancela ou o SSE desconecta | Os fragmentos retidos são descartados. O cancelamento ou a falha de transporte mantém seu estado próprio. |

A separação de deltas é irrelevante para o resultado de um wrapper válido. Testes cortam o mesmo documento em todas as posições possíveis, incluindo a cerca Markdown, a chave, escapes e o fechamento. Também há um replay com SSE real simulado pelo transporte HTTP. Nenhuma etapa faz uma segunda chamada para corrigir o formato. Para prosa já publicada, a interrupção mantém apenas os deltas entregues, como antes. Para um wrapper retido, o sistema precisa de uma conclusão normal mesmo se a última parte do JSON já chegou. JSON inválido, chave `answer` duplicada, valor textual vazio e estouro de limite falham sem recuperar texto por aproximação. [Testes determinísticos](../../tests/test_answer_output.py)

## Primeiro conteúdo visível

O teste de bancada reaplicou os mesmos deltas em memória, com e sem citações. A mediana usa sete rodadas de 20.000 repetições, incluindo a construção do filtro e o processamento até o primeiro delta não branco. Os tempos são locais. A coluna do delta mostra quando haveria exibição com a mesma entrega do transporte.

| Caso | Primeiro delta V1 → atual | Sem citações, µs V1 → atual | Com citações, µs V1 → atual |
| --- | ---: | ---: | ---: |
| Prosa | 1 → 1 | 0,10 → 0,86 | 0,84 → 1,67 |
| Espaço em delta separado e depois prosa | 2 → 2 | 0,11 → 1,03 | 1,52 → 1,84 |
| Talking Points | 1 → 1 | 0,10 → 0,86 | 0,82 → 1,74 |
| Cerca Markdown em delta separado do rótulo Python | 1 → 2 | 0,10 → 1,55 | 0,85 → 2,40 |

A prosa e os itens Markdown mantiveram o delta inicial e ficaram abaixo de 1 µs de custo adicional mediano em cada condição medida. Uma cerca entregue isoladamente espera pelo rótulo para distinguir código de um possível wrapper. O tempo dessa espera depende do intervalo entre deltas. Um wrapper válido espera pelo fim do stream. O relatório do CLI distingue a métrica histórica da primeira saída visível recebida do backend, `first_visible_token`, da primeira saída publicada, `first_displayed_content`. O Live mede esta última para a interface. [Medição reproduzível sem LLM](measure_first_visible.py)

## Verificação do Adaptive RAG V2

A análise usou a matriz BM25 existente, rótulos do golden Mobile, o código de seleção e o texto das seções. Os dois casos são regressões de seleção com evidência pertinente já recuperada. Nenhuma resposta nova foi gerada para essa verificação. [Replay preservado](../adaptive-rag-v2/selection-bm25.json) · [Golden](../retrieval_golden.jsonl) · [Regra de suporte](../../src/interview_copilot/rag/adaptive_selection.py)

| Caso | Pertinência dos trechos antes incluídos | Motivo do contexto vazio no V2 |
| --- | --- | --- |
| `mobile-07`, duas janelas de iPad | O único trecho do V1, *Process and scene ownership*, é diretamente pertinente. Diferencia inicialização do processo e recursos/transições de cena, e cita `scenePhase`. Tem relevância 2 no golden e posição 1 no pool BM25. | A passagem usa `scene` e `launch`, enquanto a pergunta fala em `window` e `setup`. A intenção final tem apenas `process` em comum com corpo e título. O caminho de corroboração exige uma segunda âncora distinta, e o título, sozinho, não estabelece suporte para a intenção anterior sobre janela. |
| `mobile-09`, objetos retidos ao fechar uma tela Flutter | Dos quatro usados pelo V1, *Allocation, retention, and native memory* é diretamente pertinente, com relevância 2 e posição 3 no pool. Ensina comparar snapshots do heap e seguir caminhos de retenção até listeners e closures. Os três trechos de integração Swift, fundamentos Flutter e fundamentos Dart são periféricos. O gold adicional *Resource ownership and regression tests* ficou fora do pool. | O trecho forte tem `object` na primeira intenção e `listener` na segunda. O V2 exige dois termos específicos no corpo da mesma intenção, um termo com corroboração, ou três termos distintos no corpo somando intenções para um candidato inicial. As duas âncoras separadas ficam aquém das três, e o título usa `retention` e `memory` em vez das palavras da pergunta. |

Uma correção independente pode medir um resgate limitado para candidatos de alta posição com paráfrases técnicas verificadas e suporte distribuído entre intenções. Para testar precisão, o conjunto deve premiar a ligação semântica *window/scene* e *setup/launch* e a combinação de objetos e listeners com retenção de heap. Deve incluir os três trechos periféricos do caso de memória e o candidato Android sobre processo que aparece em segundo no caso de iPad como negativos. Também deve separar a recuperação do segundo gold de memória, que já estava fora do pool, da seleção do trecho que chegou em terceiro. A política de retrieval permanece a mesma nesta etapa.

## Testes, arquivos e limitações

- **230 testes Python aprovados**. Inclui 12 testes novos com prosa, Markdown, JSON legítimo, wrappers, escapes, limites, cancelamento, desconexão SSE, equivalência CLI/Live e inspeção privada.
- **44 testes Swift App aprovados**, 43 na suíte padrão e o teste opt-in executado separadamente. A integração usou áudio sintetizado, SQLite temporário e Qwen 9B local. Foram duas solicitações, uma cancelada e outra concluída. A concluída teve cinco fontes e primeiro texto em 716 ms. Essa execução verifica integração e fica fora da comparação de latência.
- **6 testes Swift Capture aprovados**. Total de **280 testes aprovados**. A medição de formato e a análise dos casos Mobile foram feitas sem LLM.
- A regra de formato foi feita para a forma canônica `{"answer":"..."}`, nua ou em bloco JSON. Envelopes com campos extras, a chave grafada com escapes Unicode no próprio nome e outros formatos de serialização ficam fora da extração. A heurística de pedidos explícitos prioriza construções em inglês. Um JSON intencional com único campo `answer` sem pedido de formato reconhecível continua ambíguo. Por segurança, um prefixo ambíguo interrompido pode deixar o início de um exemplo de código indisponível.
- O teste de consistência compara o texto no ViewModel, no SQLite e nos arquivos exportados. A verificação da cópia foi pelo código de origem das duas ações, sem escrever na área de transferência do usuário.

Arquivos de produção desta etapa em [answer_output.py](../../src/interview_copilot/rag/answer_output.py), [answer.py](../../src/interview_copilot/rag/answer.py), [live_answer.py](../../src/interview_copilot/rag/live_answer.py), [main.py](../../src/interview_copilot/main.py), [answer_prompt.py](../../src/interview_copilot/rag/answer_prompt.py), [inspection.py](../../src/interview_copilot/rag/inspection.py) e [client.py](../../src/interview_copilot/llm/client.py). Testes e medição em [test_answer_output.py](../../tests/test_answer_output.py), [test_live_protocol.py](../../tests/test_live_protocol.py), [SessionTests.swift](../../macos-app/Tests/InterviewCopilotCoreTests/SessionTests.swift) e [measure_first_visible.py](measure_first_visible.py). As avaliações anteriores permanecem preservadas.
