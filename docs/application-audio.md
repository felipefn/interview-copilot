# Seleção de fonte de áudio

A seleção de aplicativo usa Core Audio Process Taps e a mesma captura
estéreo usada no modo global. O tap inclui os IDs Core Audio do aplicativo
selecionado e mantém a reprodução em `.unmuted`. O modo **System Audio**
continua disponível e é o padrão do CLI. O SpeechAnalyzer continua
transcrevendo localmente.

## Descoberta e ciclo de vida

O CLI consulta os clientes de áudio registrados com o Core Audio e
identifica cada processo pelo PID e pelo ID de objeto Core Audio. A lista
JSON inclui nome, bundle ID quando disponível, os processos associados e
se eles têm saída ativa. AppKit e informações públicas do processo ajudam
a agrupar auxiliares pelo pacote do executável e, quando disponível, pela
cadeia de processos pais. Um aplicativo recém-aberto pode aparecer apenas
depois de inicializar uma saída. Inicie a reprodução e atualize a lista.

A seleção de aplicativo é por bundle ID e inclui os processos atribuídos
ao mesmo aplicativo. Janelas, abas e instalações simultâneas com o mesmo
bundle ID podem compartilhar a fonte. Auxiliares compartilhados ou
desvinculados, como certos processos do WebKit, podem ficar sem associação.
Nesse caso, use o processo individual se conseguir identificá-lo. Um ID
de processo individual inclui a identidade de criação para evitar
reatribuição por reaproveitamento de PID.

Nas sessões individuais, a captura reavalia a composição do grupo. Ao
mudar o conjunto, desmonta o HAL, o agregado e o tap anteriores antes de
instanciar os novos. Uma interrupção curta de áudio pode ocorrer nesse
intervalo. Se o aplicativo ainda estiver aberto e perder temporariamente
todos os processos de áudio, a captura fica pausada. Quando o aplicativo
fecha, há uma janela de aproximadamente quatro segundos para reabrir com
o mesmo bundle ID. Depois disso, a sessão termina com erro de desconexão.
Um processo individual que encerra requer nova seleção.

A disponibilidade é conferida antes de preparar o pipeline. A autorização
para gravar depende da abertura do tap e das configurações de **Privacy &
Security → Screen & System Audio Recording**. O Core Audio nem sempre
expressa ausência de sinal como erro de permissão. Quando houver silêncio
inesperado, confira a reprodução, o indicador **Playing** e a autorização
do aplicativo ou do iniciador mostrado pelo macOS.

## Validação manual

```bash
swift build --package-path swift-capture
swift-capture/.build/debug/swift-capture list-audio-sources --json
swift-capture/.build/debug/swift-capture capture-system --audio-source system
swift-capture/.build/debug/swift-capture capture-system --audio-source app:com.google.Chrome
swift-capture/.build/debug/swift-capture transcribe-system --language en-US --json --audio-source app:com.google.Chrome
uv run interview-copilot live --profile mobile --language en-US --audio-source app:com.google.Chrome
```

Substitua `app:com.google.Chrome` pelo ID exibido no seu Mac. Para conferir
o isolamento, reproduza sons diferentes em dois aplicativos e compare o RMS
de cada fonte com o global. Pressione Ctrl+C para terminar. No SwiftUI,
escolha **Audio source → Capture** antes de iniciar a sessão.

O [protocolo JSON Lines](live-json-protocol.md#fonte-de-áudio) identifica a
fonte selecionada e as falhas de captura. A documentação primária descreve
os [Core Audio taps](https://developer.apple.com/documentation/CoreAudio/capturing-system-audio-with-core-audio-taps)
e o [mix estéreo de uma lista de processos](https://developer.apple.com/documentation/coreaudio/catapdescription/initstereomixdownofprocesses%3A?language=objc).

## Exercício no macOS

Dois aplicativos de teste locais, **Interview Audio Low** e **Interview Audio
High**, reproduziram tons simultaneamente. O RMS ficou em aproximadamente
0,045 no tap do primeiro, 0,170 no tap do segundo e 0,176 no global. O tap
individual retomou após reabrir o aplicativo dentro da janela de reconexão
e encerrou com código 76 quando ele permaneceu fechado. A sessão live
relatou o ID da fonte individual no JSON, transcreveu a frase sintética
e encerrou com `session.stop`.

No **Google Chrome**, um perfil temporário reproduziu um tom em uma página
local. O processo **Google Chrome Helper (Aperitif)** foi listado dentro
de `app:com.google.Chrome`, e o tap selecionado recebeu seu áudio. Os
testes de negativa de permissão usaram erros simulados, sem revogar
o acesso existente. As execuções consecutivas verificaram o encerramento
dos subprocessos.
