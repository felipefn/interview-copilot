# Answer Styles & Language Adaptation

## Configuração e prompts

A apresentação agora separa **estilo** (Natural, Talking Points, Detailed), **inglês** (B1, B2, C1) e **profundidade técnica** (Basic, Adaptive, Advanced). A composição do prompt fica num módulo compartilhado. O nível de inglês muda o vocabulário e a estrutura das frases. O nível técnico governa mecanismos, condições e trade-offs. Adaptive ajusta a profundidade às intenções e à dificuldade da pergunta. A política mantém os termos técnicos que a resposta precisa, inclusive em B1. [Configuração e regras de apresentação](../../src/interview_copilot/answer_presentation.py)

- Natural pede abertura direta, frases curtas, contrações naturais e progressão oral. Uma definição simples tem 40–65 palavras como referência. Perguntas avançadas ou compostas podem exigir mais espaço.
- Talking Points pede quatro a sete tópicos breves com palavras-chave em negrito, ou menos se isso cobrir a pergunta. Detailed pede estrutura, mecanismos, condições, trade-offs e exemplos quando úteis, com 120–200 palavras de referência para questões substanciais.
- Os três estilos pedem precisão factual, preservação dos qualificadores e reconhecimento de incerteza. STAR é uma opção para exemplos passados sustentados por experiência confirmada que efetivamente coube no contexto. Premissas sem experiência confirmada são reformuladas como hipóteses. A revisão após a primeira rodada também pede que exemplos fiquem restritos a um registro pertinente e preservem as condições exatas do teste.
- SwiftUI grava as opções no mecanismo existente de preferências. Configurações anteriores decodificam como **C1 e Adaptive**. B1 aparece com indicação de prática oral. Os argumentos `--answer-style`, `--english-level` e `--technical-depth` estão disponíveis em `live` e `rag answer`. O launcher omite os dois novos argumentos nos valores padrão, e o protocolo mantém o mesmo esquema de eventos. O Answer Inspector apresenta nível e profundidade como campos opcionais, no mesmo envelope opt-in. O histórico anterior continua legível pelo esquema existente. [Configuração Swift](../../macos-app/Sources/InterviewCopilotCore/Models/SessionConfiguration.swift) · [Launcher](../../macos-app/Sources/InterviewCopilotCore/Services/BackendLaunch.swift) · [Inspector](../../src/interview_copilot/rag/inspection.py)

Exemplo de comando para prática de inglês falado com profundidade avançada:

```sh
interview-copilot rag answer "How should an API retry a request safely?" \
  --profile ai --answer-style natural --english-level B1 --technical-depth advanced
```

## Avaliação controlada

A matriz cobre Mobile, AI e Hybrid. Usa a definição de Flutter, o desenho avançado de um benchmark de RAG, a pergunta composta sobre fila offline e teste de recuperação, e um desacordo de migração. As rubricas são as da regressão técnica. Qwen 9B MLX, API nativa local, BM25, temperatura 0, limite de 384 tokens, janela de 8.192 e política de reasoning do backend seguem a configuração anterior. Os artefatos registram as mensagens efetivamente enviadas. O avaliador leu as respostas com acesso às condições. Os julgamentos de idioma são estimativas de adequação oral. [Naturalidade anterior](../spoken/README.md) · [Geração anterior](../adaptive/README.md) · [Regressão técnica](../technical-regression/REPORT.md) · [Inspector](../answer-inspector/REPORT.md)

O desenho separa três comparações. Natural C1 usa os quatro controles históricos adaptativos. B1, B2 e C1 são comparados em Natural com a mesma primeira versão de prompt, nas duas perguntas Mobile e AI. Para Talking Points e Detailed, cada pergunta tem um controle contemporâneo com as instruções anteriores no mesmo estilo e nível. A profundidade permanece Adaptive em todas as gerações. As três perguntas reservadas ficaram de fora. [Executor](run_styles.py) · [Controles históricos](../adaptive-rag-v2/results/manifest.json)

### Revisão qualitativa

| Comparação | Mobile, definição | AI, desenho do benchmark |
| --- | --- | --- |
| Natural C1 anterior → primeira revisão | Preservou os três conceitos exigidos. A nova resposta repetiu benefícios e acrescentou uma garantia de consistência visual exagerada. O controle arquivado era mais curto. | Preservou a recomendação de dividir por origem. O trecho sobre *hard negatives* desvia da unidade de reamostragem, que segue ausente. |
| Natural B1 → B2 → C1, primeira revisão | B1 usou frases e vocabulário mais simples, mas descreveu a interface como uniforme em todos os dispositivos e explicou menos a composição de widgets. B2 preservou os três conceitos com linguagem menos idiomática que C1. As três respostas passaram da faixa de referência de 40–65 palavras. | B1 comunica a ideia de vazamento de modo acessível, mas sugere sem suporte que as paráfrases gerariam vetores idênticos e recuperação perfeita. B2 e C1 propõem o agrupamento por solicitação original. As três deixam de especificar uma estimativa de incerteza por grupo e a comparação sob o mesmo protocolo. |
| Talking Points C1 anterior → primeira revisão | Ganhou negrito em todos os bullets. Ficou ligeiramente mais curta, com uma afirmação injustificada sobre unificação do release. | Ganhou negrito, mas passou de cinco para sete tópicos e repetiu aberturas. Alguns itens abordam limiares e versionamento em vez da unidade de avaliação pedida. |
| Detailed C1 anterior → primeira revisão | O controle explicou toolkit e código compartilhado, com pouca explicação do mecanismo. A nova resposta acrescentou composição e renderização, mas trouxe um relato profissional sem suporte. | As duas respostas separam diagnóstico e incerteza em blocos. A nova é mais curta, mas continua confundindo métricas e estratificação com a necessidade de preservar grupos de paráfrases ao estimar a incerteza. |

No cenário Mobile de migração, a primeira revisão fala no condicional e inclui restrições, protótipo, escalonamento e registro da decisão. Ouvir explicitamente as posições e definir métricas para a comparação continuaram insuficientes. No cenário Hybrid, a primeira revisão descreve a fila e o teste de reinício, mas adiciona recência, condições de rede e um servidor de teste com atrasos que o registro não documenta. O controle arquivado ficava mais próximo do fixture. A versão final recebeu uma instrução mais estrita sobre preservar as condições registradas, e reprimiu relatos pessoais em perguntas técnicas que não os pedem. Esses ajustes de grounding ficaram sem uma nova geração nessas duas condições. [Registro profissional fictício](../technical-regression/candidate-fixture.toml) · [Respostas completas](results)

### Duas reexecuções com o prompt refinado

Na definição Mobile em Natural C1, a resposta caiu de **101 para 68 palavras**, em um parágrafo, mantendo definição, widgets, renderização e a necessidade ocasional de integração nativa. O controle arquivado também tinha 68 palavras. A diferença observada foi a retirada da garantia de consistência visual e de parte das digressões, com linguagem ainda relativamente formal. [Controle arquivado](../adaptive-rag-v2/results/tr-widgets.json) · [Primeira revisão](results/tr-widgets--natural--C1.json) · [Reexecução](results/tr-widgets--natural--C1--refined.json)

No benchmark AI em Talking Points C1, o ajuste reduziu a resposta de **181 para 140 palavras** e o tópico mais longo de **30 para 22 palavras**, com sete tópicos em negrito. O controle anterior tinha 123 palavras e cinco tópicos. A reexecução melhorou em relação à primeira revisão e passou a pedir que a divisão respeite a origem, mas ainda superou o controle em comprimento, repetiu aberturas e fez um comentário profissional alheio à pergunta. Nenhuma variante explicou o cálculo da incerteza por grupo. [Controle](results/dev-ai-paraphrase-split--talking-points--C1--legacy.json) · [Reexecução](results/dev-ai-paraphrase-split--talking-points--C1--refined.json)

### Tokens, latência e orçamento

O replay confirmou a igualdade das passagens técnicas incluídas, dos registros profissionais e dos parâmetros do modelo com os controles arquivados. Palavras usam contagem de termos com hífen e contrações internas. TTFT da tabela é o primeiro texto visível observado pelo Live. A ordem das rodadas e o cache do LM Studio ficaram livres, portanto os tempos descrevem as execuções, sem isolar o custo de uma instrução. [Métricas das 22 respostas](metrics.json) · [Verificação de condições](measure.py)

| Comparação | Palavras, antes → depois | Tokens de entrada / saída, antes → depois | Primeiro texto, ms | Ponta a ponta, ms |
| --- | ---: | ---: | ---: | ---: |
| Mobile, Natural C1, histórico → inicial → refinado | 68 → 101 → 68 | 977/89 → 1.007/127 → 1.060/93 | 2.214 → 2.624 → 2.465 | 3.961 → 5.585 → 4.282 |
| AI, Natural, B1 → B2 → C1, primeira revisão | 112 → 128 → 99 | 1.411/139 → 1.407/161 → 1.407/125 | 7.479 → 7.640 → 7.905 | 11.801 → 12.874 → 16.423 |
| Mobile, Natural, B1 → B2 → C1, primeira revisão | 116 → 127 → 101 | 1.011/146 → 1.007/157 → 1.007/127 | 4.160 → 5.494 → 2.624 | 8.660 → 10.082 → 5.585 |
| Hybrid, Natural C1, histórico → inicial | 71 → 142 | 1.296/95 → 1.391/172 | 161 → 9.510 | 2.045 → 18.308 |
| Mobile, Talking Points C1, anterior → inicial | 76 → 71 | 1.057/110 → 1.007/112 | 5.217 → 4.860 | 9.186 → 8.727 |
| AI, Talking Points C1, anterior → inicial → refinado | 123 → 181 → 140 | 1.592/162 → 1.541/244 → 1.582/201 | 8.699 → 7.471 → 4.791 | 14.509 → 16.190 → 10.742 |
| Mobile, Detailed C1, anterior → inicial | 82 → 167 | 1.007/102 → 1.022/212 | 5.823 → 4.818 | 9.235 → 12.856 |
| AI, Detailed C1, anterior → inicial | 211 → 184 | 1.542/256 → 1.556/226 | 6.491 → 6.813 | 14.533 → 14.407 |

Foram **18 novas gerações**, 16 na matriz inicial e duas de refinamento, mais quatro controles Natural reaproveitados. O maior consumo foi 256 tokens de saída, abaixo do limite de 384. A amostra suporta manter a reserva atual. Também mostra que linguagem mais simples pode exigir mais palavras e que detalhamento, extensão e precisão não se movem juntos. Nenhuma resposta da amostra foi exibida com um wrapper JSON. Os testes determinísticos de Output Format Reliability continuaram aprovados. [Matriz inicial](results/manifest.json) · [Reexecuções](results/follow-up.json)

## Testes, arquivos e limitações

**286 testes aprovados**, sendo 237 Python, 43 Swift App e 6 Swift Capture. Os cinco novos testes Python cobrem separação das dimensões, STAR condicionado ao registro, caso fictício, defaults e encaminhamento pelo CLI. Os testes Swift existentes agora verificam a persistência das opções, migração por defaults e argumentos do launcher. O teste Swift opt-in de áudio com Qwen ficou de fora para respeitar o teto de gerações.

A matriz mostra ganho de formatação em Talking Points e melhora da definição oral após a segunda revisão. Ela também mostra que o Qwen ainda excede a concisão pedida, omite conceitos de avaliação e acrescenta detalhes profissionais ausentes. Não há evidência suficiente para afirmar manutenção de precisão em todos os cenários ou superioridade geral de naturalidade. Basic e Advanced foram cobertos por testes de composição do prompt, sem comparações de geração. A adaptação de inglês foi avaliada por leitura, sem certificação CEFR nem teste de pronúncia. Os refinamentos de grounding e os efeitos em outras combinações de estilo e inglês ainda precisam de avaliação específica.

Arquivos desta etapa em [answer_presentation.py](../../src/interview_copilot/answer_presentation.py), [answer_prompt.py](../../src/interview_copilot/rag/answer_prompt.py), [answer.py](../../src/interview_copilot/rag/answer.py), [live_answer.py](../../src/interview_copilot/rag/live_answer.py), [live.py](../../src/interview_copilot/live.py), [cli.py](../../src/interview_copilot/rag/cli.py), [inspection.py](../../src/interview_copilot/rag/inspection.py), [SidebarView.swift](../../macos-app/Sources/InterviewCopilot/Views/SidebarView.swift), [SessionConfiguration.swift](../../macos-app/Sources/InterviewCopilotCore/Models/SessionConfiguration.swift), [BackendLaunch.swift](../../macos-app/Sources/InterviewCopilotCore/Services/BackendLaunch.swift) e [AnswerInspection.swift](../../macos-app/Sources/InterviewCopilotCore/Models/AnswerInspection.swift). Testes em [test_answer_presentation.py](../../tests/test_answer_presentation.py), [SettingsTests.swift](../../macos-app/Tests/InterviewCopilotCoreTests/SettingsTests.swift) e [BackendDiagnosticsTests.swift](../../macos-app/Tests/InterviewCopilotCoreTests/BackendDiagnosticsTests.swift). As avaliações anteriores foram preservadas.
