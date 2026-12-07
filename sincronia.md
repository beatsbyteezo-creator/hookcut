# Relatório de sincronia do Hookcut

## Medição

Cinco palavras faladas por voz sintética do Windows, com começo e fim medidos na forma de onda. A transcrição de controle foi montada a partir desses limites para medir o editor e o exportador sem misturar erros do reconhecimento. Quadros vermelhos foram colocados no vídeo nos mesmos instantes. O teste decodificou o MP4 final e comparou as bordas do áudio com o primeiro e o último quadro das legendas amarelas e dos marcadores vermelhos. Diferenças positivas indicam atraso visual. As saídas foram inspecionadas com ffprobe.

OK significa erro absoluto abaixo de 80 ms em todas as comparações da linha. A diferença de duração entre trilhas precisa ficar abaixo de 40 ms.

| Fonte | Silêncio | Remoções | Áudio × vídeo (ms) |
|---|---|---:|---:|
| 30/1 CFR | Desligado | 0 | 0.000 |
| 30/1 CFR | Ligado | 6 | 0.000 |
| 60000/1001 CFR | Desligado | 0 | 0.009 |
| 60000/1001 CFR | Ligado | 6 | 0.009 |
| 60000/1001 VFR, áudio inicial 226,780 ms e 44,1 kHz | Desligado | 0 | 0.009 |
| 60000/1001 VFR, áudio inicial 226,780 ms e 44,1 kHz | Ligado | 6 | 0.009 |

### 30/1 CFR — silêncio desligado

| Palavra | Legenda início | Legenda fim | Imagem início | Imagem fim | Resultado |
|---|---:|---:|---:|---:|---|
| start | +21.8 | +18.3 | +21.8 | +18.3 | OK |
| window | +26.4 | +2.1 | +26.4 | +2.1 | OK |
| middle | +26.1 | +8.0 | +26.1 | +8.0 | OK |
| yellow | +26.4 | +11.4 | +26.4 | +11.4 | OK |
| finish | +16.4 | -2.5 | +16.4 | +30.8 | OK |

### 30/1 CFR — silêncio ligado

| Palavra | Legenda início | Legenda fim | Imagem início | Imagem fim | Resultado |
|---|---:|---:|---:|---:|---|
| start | +21.8 | +18.3 | +21.8 | +18.3 | OK |
| window | +26.4 | +2.1 | +26.4 | +2.1 | OK |
| middle | +26.1 | +8.0 | +26.1 | +8.0 | OK |
| yellow | +26.4 | +11.4 | +26.4 | +11.4 | OK |
| finish | +16.4 | +30.8 | +16.4 | +30.8 | OK |

### 60000/1001 CFR — silêncio desligado

| Palavra | Legenda início | Legenda fim | Imagem início | Imagem fim | Resultado |
|---|---:|---:|---:|---:|---|
| start | +6.6 | +4.6 | +6.6 | +4.6 | OK |
| window | +13.9 | +6.8 | +13.9 | +6.8 | OK |
| middle | +16.0 | -1.5 | +16.0 | +15.1 | OK |
| yellow | +18.8 | +4.3 | +2.2 | +4.3 | OK |
| finish | +11.9 | +10.2 | +11.9 | +10.2 | OK |

### 60000/1001 CFR — silêncio ligado

| Palavra | Legenda início | Legenda fim | Imagem início | Imagem fim | Resultado |
|---|---:|---:|---:|---:|---|
| start | +6.6 | +4.5 | +6.6 | +4.5 | OK |
| window | -2.8 | +6.8 | +13.9 | +6.8 | OK |
| middle | +16.0 | +15.1 | +16.0 | +15.1 | OK |
| yellow | +18.9 | +21.0 | +2.2 | +4.4 | OK |
| finish | +11.9 | +10.3 | +11.9 | +10.3 | OK |

### 60000/1001 VFR, áudio inicial 226,780 ms e 44,1 kHz — silêncio desligado

| Palavra | Legenda início | Legenda fim | Imagem início | Imagem fim | Resultado |
|---|---:|---:|---:|---:|---|
| start | +6.9 | +4.8 | +6.9 | +4.8 | OK |
| window | +14.1 | +7.0 | +14.1 | +7.0 | OK |
| middle | +16.3 | -1.4 | +16.3 | +15.2 | OK |
| yellow | +19.1 | +4.6 | +19.1 | +4.6 | OK |
| finish | +12.1 | +10.4 | +12.1 | +27.1 | OK |

### 60000/1001 VFR, áudio inicial 226,780 ms e 44,1 kHz — silêncio ligado

| Palavra | Legenda início | Legenda fim | Imagem início | Imagem fim | Resultado |
|---|---:|---:|---:|---:|---|
| start | +7.5 | +4.8 | +7.5 | +4.8 | OK |
| window | -2.6 | +7.0 | +14.1 | +7.0 | OK |
| middle | +16.3 | +15.3 | +16.3 | +15.3 | OK |
| yellow | +19.1 | +21.3 | +19.1 | +4.6 | OK |
| finish | +12.2 | +10.5 | +12.2 | +27.1 | OK |

## Causas e verificações

- As legendas do MP4 já descontavam as remoções, mas a prévia, os trechos de fundo, a música e o FFmpeg usavam cálculos diferentes. O backend agora fornece um mapa de segmentos retidos com origem e início no resultado. A prévia usa a mesma origem para exibir, buscar e sincronizar. Verifiquei a ida e volta do mapa da prévia em JavaScript.
- O código arredondava 60000/1001 para 60 na saída e algumas operações internas arredondavam a taxa decimal. Agora a saída usa a fração exata informada pelo ffprobe. VFR foi mantido na fonte e convertido para CFR no exportador, antes dos recortes.
- O exportador reiniciava PTS de cada trecho e concatenava áudio e vídeo juntos, permitindo que a maior duração escolhesse o começo do trecho seguinte. Agora recorta áudio e vídeo no mesmo mapa, concatena em trilhas próprias e remonta o relógio CFR dos quadros por índice.
- O caminho normal já recodificava. Removi a busca anterior à entrada no caminho normal e deixei o corte preciso no filtro. A ampliação opcional ainda decodifica o intervalo para imagens, e não fez parte da medição.
- A extração para Whisper e para a forma de onda ignorava a origem da trilha. As duas agora preenchem atrasos iniciais via aresample. A exportação faz o mesmo a 48 kHz, compensa lacunas, respeita a duração planejada e preserva a posição relativa das trilhas. A versão do cache do Whisper mudou para novas transcrições; transcrições salvas continuam acessíveis.
- Encontrei 88,7 ms na última palavra com remoção ligada na primeira rodada. O detector cortava dentro de uma fala de baixa energia. Passei a proteger as palavras da transcrição com 50 ms de margem. Repeti as seis combinações; o maior desvio absoluto foi de 30,8 ms e a maior diferença entre durações foi de 0,009 ms.
- B-roll e música usam o relógio editado na prévia. Na exportação, o fundo e a música são montados sobre a duração do mapa. O botão de diagnóstico exporta até 12 s, exibe a diferença entre durações e registra os dados e deslocamentos no hookcut.log. O botão não reconhece e compara fonemas por conta própria.

## Limites

- O teste não mede a precisão do reconhecimento Whisper em fala real. Use Transcrever novamente em um projeto que já tinha uma transcrição com origem deslocada.
- A conferência numérica inclui a função de tempo da prévia, mas não mede a latência de reprodução da placa de som, o tempo de busca do WebView, nem garante desempenho sob buffer.
- Os testes mediram o caminho normal da exportação, sem intro, outro, ampliação por IA nem alteração de velocidade. O controle de velocidade atual é só para reprodução; não altera a duração exportada.

## Teste adicional com efeitos

Em uma primeira execução com música em loop, remoção de silêncio, redução de ruído, normalização e B-roll, a exportação não avançou. Limitei o preenchimento de áudio e a leitura em loop à duração do trecho. O reteste com todos os mesmos efeitos passou. O vídeo durou 3,636967 s, o áudio 3,636958 s, a saída foi 60000/1001 fps e o áudio foi 48 kHz. Diferença de duração: 0,009 ms. Neste teste extra medi as durações, sem repetir a medição por palavra contra o áudio misturado.
