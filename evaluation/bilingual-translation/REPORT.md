# Bilingual Question & Answer Translation

## Integração

A tradução opcional utiliza o Apple Translation Framework. **Translation Enabled** fica desativado por padrão. O usuário pode escolher separadamente **Translate Questions** e **Translate Answers**, com **Portuguese (Brazil)** como destino. O aplicativo salva essas preferências. O painel Live mantém o inglês como conteúdo principal, mostra o estado e o resultado em áreas secundárias e oferece **Hide Translations**, **Show Translations**, **Retry Translation**, **Copy English** e **Copy Portuguese**.

A fila recebe a pergunta interpretada efetivamente utilizada pelo backend. Em uma regeneração, usa o texto processado daquela versão, incluindo correções. Quando o evento de interpretação não está disponível, usa o texto disponível da geração encerrada. A fila recebe a resposta processada apenas após **Completed**. Uma resposta parcial de uma geração cancelada continua disponível em inglês. A tradução fica fora da transcrição, do retrieval, do Qwen, dos eventos do backend e do conteúdo bruto do Answer Inspector.

O editor e o Live usam sessões da Apple com lifecycles distintos. O editor só chama `prepareTranslation()` após confirmação explícita, fora de uma sessão Live. A preparação pode retornar enquanto um download continua no sistema. O app consulta o estado depois da chamada. No Live, o inicializador `installedSource` usa recursos já instalados e não inicia downloads. O código compila para o target macOS 26.0. No macOS 26.4 ou posterior, seleciona a estratégia tradicional `lowLatency` de forma explícita. A versão instalada usada na avaliação foi macOS 26.7.3, com SDK 27.2. [Inicialização instalada](https://developer.apple.com/documentation/translation/translationsession/init%28installedsource%3Atarget%3A%29) · [Preparação de idiomas](https://developer.apple.com/documentation/translation/translationsession/preparetranslation%28%29)

## Português do Brasil e validação nativa

A consulta no Mac listou `pt-Latn-BR` com região explícita `BR` e informou o par inglês dos EUA e português do Brasil como suportado. A consulta do par indicou `pt-PT` como suportado em uma primeira sondagem, embora a lista tradicional não o apresentasse. Por isso, a implementação exige a região `BR` tanto na lista de idiomas quanto na resposta do serviço. Um resultado regional genérico não é publicado sob o rótulo pt-BR. [Sondagem no Mac](native-availability.jsonl) · [API de disponibilidade](https://developer.apple.com/documentation/translation/languageavailability)

Após autorização, a preparação foi aberta na sessão gráfica do macOS via Launch Services. A primeira verificação após `prepareTranslation()` ainda mostrou `supported`. O volume havia retornado erro de falta de espaço em operações locais. A remoção de seis caches descartáveis recuperou cerca de 900 MiB e uma consulta posterior confirmou `installed`. A sequência não permite atribuir a demora da instalação exclusivamente ao espaço. [Registro da preparação](native-preparation.log)

Os seis textos foram traduzidos pelo serviço de produção com os recursos instalados. Cada resultado passou pela verificação da região `BR` retornada na resposta do framework.

| Exemplo fictício | Tradução ou trecho em pt-BR | Latência nativa |
| --- | --- | ---: |
| Pergunta fundamental | “O que é um índice de banco de dados?” | 664 ms |
| Pergunta avançada | “Como você manteria uma nova tentativa de pagamento idempotente e se recuperaria de um tempo limite?” | 153 ms |
| Natural | “Acelera as pesquisas, mas adiciona trabalho às gravações.” | 135 ms |
| Talking Points | A lista preservou marcadores e negrito, como em “**Verifique a solicitação**”. | 107 ms |
| Resposta comportamental | “Pedi a cada colega de equipe que explicasse sua preocupação.” | 64 ms |
| Código e identificadores | `sendRequest`, `URLSession`, o URL e o bloco Swift permaneceram intactos. | 32 ms |

O primeiro tempo inclui o aquecimento observado na execução. Os exemplos com formatação e código apresentaram maiúsculas no meio de frases em pontos onde a prosa foi dividida para proteger literais. [Resultados completos](native-examples.jsonl)

Os mesmos seis textos foram traduzidos com a rede de saída bloqueada para o processo da sondagem. Como controle, uma tentativa de conexão ao LM Studio local sob a mesma restrição falhou. Os seis resultados de texto coincidiram com os do teste anterior. O isolamento se aplicou ao processo da sondagem. Os serviços do macOS permaneceram sob a configuração habitual do dispositivo. [Execução com rede bloqueada](native-offline.jsonl) · [Controle da restrição](network-control.log)

## Concorrência, formato e privacidade

- A fila tem uma operação ativa e até 12 pendentes. Pedidos explícitos têm prioridade, seguidos pela pergunta selecionada. Se lotar, uma entrada de menor prioridade pode ser adiada até a seleção ou um novo pedido. O estado inclui sessão, pergunta, geração, campo, idioma e conteúdo. Selecionar uma geração que já possui a tradução reutiliza o resultado. Alterar o conteúdo ou reiniciar a sessão invalida o trabalho anterior.
- O serviço é injetável. Uma versão atrasada só pode atualizar a entrada correspondente. Um cancelamento pede ao framework que encerre a operação e invalida seu resultado, inclusive se a resposta chegar depois. Stop mantém a consulta em memória. Start limpa a sessão anterior. Ao sair, a fila e os resultados são descartados. A seleção continua independente do streaming do backend.
- O app separa blocos de código, trechos inline, URLs, destinos de links, nomes técnicos reconhecidos e estrutura Markdown antes de traduzir a prosa em lote. O texto em inglês permanece intacto. A separação pode reduzir a fluidez ao redor de um trecho protegido. Markdown incomum e identificadores sem padrão reconhecível ainda podem exigir revisão. O resultado de cada versão fica em memória até o descarte, de modo que esse espaço cresce com o número de versões traduzidas.
- Apenas as preferências são persistidas. Nenhum texto traduzido é inserido no SQLite ou em arquivos temporários do app. A política do perfil gerenciado continua aplicada. Segundo a Apple, as traduções ocorrem no dispositivo. O sistema pode coletar métricas de uso e desempenho, incluindo identificador do app e idiomas, sem incluir o conteúdo original ou traduzido. A execução com rede bloqueada para a sondagem está registrada acima. [Privacidade do TranslationSession](https://developer.apple.com/documentation/translation/translationsession)

## Validação na janela SwiftUI

Uma compilação descartável da janela de produção capturou duas perguntas de áudio sintético com o Qwen 3.5 9B MLX em localhost e o Apple Translation instalado. A automação observou o inglês em streaming antes da tradução da resposta, exercitou ocultar e mostrar as traduções, consultou a versão anterior e voltou a Follow Latest. Stop preservou a tradução da seleção. O diretório temporário de histórico permaneceu ausente. [Janela com tradução nativa](window-native.jsonl) · [Automação](TranslationHarness.swift)

| Pergunta sintética | Primeiro conteúdo em inglês | Geração principal | Tradução da pergunta | Tradução da resposta |
| --- | ---: | ---: | ---: | ---: |
| Índice de banco de dados | 1,32 s | 3,28 s | 140 ms | 245 ms |
| Idempotência em pagamento | 1,30 s | 4,99 s | 38 ms | 343 ms |

O pico residente do processo SwiftUI foi de 128,9 MiB na janela pronta e de 146,8 MiB ao finalizar a sessão. A diferença inclui renderização, caches e o estado das respostas no processo do app. A medição exclui os processos do modelo e dos serviços do macOS. O ensaio anterior com um serviço injetado de 350 ms serviu para verificar a interface durante a espera. Suas condições não fornecem um controle para atribuir diferenças de latência ou memória à tradução. [Janela com serviço simulado](window-simulated.jsonl)

## Testes

**325 testes aprovados**, incluindo o ensaio Swift opt-in com áudio sintético e Qwen local.

| Suíte | Aprovados |
| --- | ---: |
| Python | 258 |
| Swift App | 61 |
| Swift Capture | 6 |

Os testes novos cobrem preferências, desativação, pergunta estável, resposta final, preservação do inglês e da estrutura, navegação e regeneração, reutilização, limite da fila, prioridade, cancelamento e resultados atrasados após reinício, falha e retry, recursos indisponíveis, encerramento, streaming independente e ausência de traduções no SQLite.

## Arquivos alterados

| Área | Arquivos |
| --- | --- |
| App SwiftUI e encerramento | `InterviewCopilot/InterviewCopilotApp.swift`, `InterviewCopilot/Views/{PracticeView,SidebarView,TranslationViews}.swift` |
| Núcleo do app | `InterviewCopilotCore/Models/{SessionConfiguration,TranslationPreferences}.swift`, `InterviewCopilotCore/Services/{LocalTranslationService,LiveTranslationQueue,TranslationDocument}.swift`, `InterviewCopilotCore/ViewModels/SessionViewModel.swift` |
| Testes | `macos-app/Tests/InterviewCopilotCoreTests/{TranslationTests,SessionTests,SettingsTests}.swift` |
| Validação e relatório | `evaluation/bilingual-translation/` |

## Limitações restantes

O idioma de origem desta etapa é o inglês. O formato principal da resposta é preservado, mas a tradução é feita em trechos quando precisa manter literais, o que pode afetar fluidez e capitalização. A verificação de rede isolou o processo da sondagem. A avaliação foi curta e não mede o consumo em sessões longas nem a qualidade geral de tradução.

## Reprodução

Na raiz do projeto, compile a sondagem e rode-a com os idiomas instalados no macOS.

```sh
sh evaluation/bilingual-translation/build-probe.sh /tmp/ic-translation-examples
/tmp/ic-translation-examples
```

O mesmo binário pode ser usado com a rede externa desconectada para a validação offline. Para reproduzir a janela, compile o fixture no macOS com áudio, LM Studio local e o Qwen disponíveis. O modo padrão usa a Apple. Use `IC_TR_SIMULATED=1` apenas para reproduzir o ensaio simulado.

```sh
fixture=$(mktemp -d /private/tmp/ic-translation-live.XXXXXX)
sh evaluation/bilingual-translation/build-fixture.sh "$fixture"
env IC_TR_DIRECTORY="$fixture" IC_TR_PROJECT="$PWD" IC_TEMPERATURE=0 \
  "$fixture/Translation Fixture.app/Contents/MacOS/InterviewCopilot"
```
