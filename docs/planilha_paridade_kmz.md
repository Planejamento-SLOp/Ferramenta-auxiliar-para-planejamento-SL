# Paridade DKVA × Planilha PS ATLZ × KMZ de referência

Revisão de 30/11/2026. Substitui a versão anterior deste arquivo, cujo diagnóstico do
erro de plotagem estava incorreto (ver seção 3).

## 1. Fontes usadas e hierarquia

| Fonte | Uso |
|---|---|
| `Planilha_PS_ATLZ.xlsx` (abas Control, HALO, VA_Nariz, VA_VentoCauda, Parachutes, DADOS) | Fórmulas — fonte de verdade dos valores |
| `MEMENTO_NOAA_QLVA.pdf` (Curso de Salto Livre, "Padronizações para lançamento no Google Earth") | Sequência e sentido das retas no Google Earth |
| `Lançamento_Nariz.kmz`, `Lançamento_Cauda.kmz`, `Lançamento_Boca_do_Cone.kmz` | "Configuração do Earth em anexo": geometria de referência (alvo Resende −22.474983, −44.477361) |
| `Ajustes_necessários_lançamento.docx` | Requisitos do usuário para a aba DKVA |

O app de referência (firstofheroes) não pôde ser aberto neste ambiente; a comparação foi
feita com os três KMZ de referência.

## 2. Fórmulas (conferidas célula a célula — sem alteração)

| Grandeza | Planilha | Código |
|---|---|---|
| V, G | `Parachutes!B2:C4` — Scorpion 190 30,73/3,53; Merlin 260 28,58/3,95; VP 300 23,69/3,20 | `calc_dkva.CANOPY_CATALOG` (fonte única) |
| Δh | `Control!B10 = B6 − B7` | `va_distance` |
| Vv | `Control!B11 = V×1,68781/G`; `B12 = ×0,3048` | `vertical_speed_fps/mps` |
| W | `HALO!J19` = média das intensidades do velame | `mean_wind()["speed_kt"]` |
| VA contra o vento | `VA_Nariz!B26 = (Δh/Vv)×(V−W)×1,68781×0,3048×0,75` | `va_distance` |
| VA a favor | `VA_VentoCauda!B26` (sem 0,75) | `va_tailwind_distance` (tabela de sensibilidade) |
| D do velame no HALO | `HALO!I22 = VA_Nariz!B26` | `va_m = va_headwind_m` para **todos** os tipos |
| QL | `HALO!I52 = 3 × V × (lançamento − comandamento)/1000` | `free_fall_distance` |
| Margem | `HALO!I32` (<1000→200; <2000→400; <3000→800; <4000→1000; senão 0) | `safety_margin` |
| Dispersão | `HALO!I28 = NB×I×Vel`; `I29 = ½ NB×I×Vel` | `dispersion_distance` |
| Vel/arrasto | `DADOS`: C-390, C-105 70 m/s e 300 m; C-95, BEECH99 60 m/s e 300 m; GRAN C, CARAV, HP 40 m/s e 150 m | `calc_dkva.AIRCRAFT` |
| Entradas | `HALO!M31:M34`; navegação `M35` | `launch_entry_headings`, `navigation_axis_magnetic` |

### Caso de teste — valores reproduzidos (pytest, tolerância ±0,5 m)

| Paraquedas | Vv (ft/s) | VA Nariz (m) | VA Cauda (m) | Margem (m) |
|---|---|---|---|---|
| Scorpion 190 | 14,693 | 2303,5 | 5536,2 | 800 |
| Merlin 260 | 12,212 | 2499,8 | 6298,7 | 800 |
| VP 300 | 12,495 | 1839,1 | 5350,7 | 400 |

QL 263,25 m; dispersão 2100 m (Boca do Cone 2 × 1050 m); arrasto C-390 300 m. Os valores
coincidem com a planilha. A coluna "VA Cauda" é a fórmula de `VA_VentoCauda`; ela **não**
é a reta plotada (ver 3.3).

## 3. Diagnóstico — por que a dispersão (e outras retas) saíam erradas no KMZ

A serialização KML estava correta (ordem `lon,lat,alt`, metros, WGS-84/GeographicLib). Os
erros estavam antes dela.

### 3.1 Distâncias "congeladas" no editor de segmentos (causa do sintoma relatado)

`planning_ui._overrides_from_editor` gravava **todas** as linhas do editor como
sobrescrita manual. No rerun seguinte, o editor era preenchido com esses valores salvos, e
não com os recalculados. Resultado: a métrica "Dispersão total" mostrava o valor novo, mas
o KMZ continuava com a dispersão da primeira tela (NB = 7 padrão → 1470 m). O mesmo
acontecia com VA, QL e arrasto ao trocar o paraquedas, a aeronave ou as camadas.

Evidência (teste de interface com `streamlit.testing`, versão anterior, NB = 10):
métrica 2100 m × segmento plotado 1470 m; com Scorpion selecionado, VA plotada 1839,1 m
(valor do VP 300). Arquivo `smoke_streamlit_antes.txt`.

**Correção:** só ficam guardados os valores que o MSL realmente alterou; o restante
acompanha o cálculo.

### 3.2 Sequência e sentido das retas (`calc_dkva.launch_segment_specs`)

| Tipo | Antes | Agora (memento + KMZ de referência + HALO) |
|---|---|---|
| Nariz | QL → **margem** → dispersão **no azimute do VA** (afastando do alvo) → arrasto | QL → dispersão no **contra-azimute do VA** → arrasto no mesmo sentido → PS (`PS = PSP − Arrasto`); Limite = fim da QL + arrasto |
| Cauda | QL → margem → dispersão → arrasto, todos **em direção ao alvo**; limite com arrasto invertido | QL → **somente o arrasto**, paralelo ao VA e no mesmo sentido → PS (`PS = PSP + Arrasto`); Limite = QL do último homem a partir do alvo + arrasto paralelo ao VA |
| Boca do Cone | Margem → ½ dispersão; **PS 1 em VA+90°** com a entrada M33 | Margem (contra-azimute do VA) → ½ dispersão + arrasto para cada lado; **PS 1 em N27 (VA−90°)** com entrada M33 e PS 2 em N25 (VA+90°) com entrada M34, de modo que a aeronave entra voando para o centro e o arrasto leva o saltador ao fim da dispersão |

Conferência com os KMZ de referência (VA 1106 m/350°, QL 531 m/298°, dispersão 720 m,
arrasto 300 m, margem 400 m): diferença máxima de 8,3 m. Os KMZ de referência foram
traçados à mão (por exemplo, 349,9°, 298,1°, 1106,1 m). O teste usa tolerância de 10 m.

### 3.3 VA da Cauda

A versão anterior usava `VA_VentoCauda` (V+W, sem 0,75) na reta da Cauda. O HALO usa uma
única D (`I22 = VA_Nariz!B26`), e o KMZ de referência da Cauda tem a mesma reta de velame
do Nariz. **Correção:** a VA contra o vento é usada nos três tipos.

### 3.4 Declinação, proas de entrada e reta do 1' fora

O app guarda a declinação com sinal WMM (oeste negativo; o campo informa "magnético =
verdadeiro − declinação"). `launch_entry_headings` e `navigation_axis_magnetic`, porém,
**somavam** a declinação, como a planilha faz com o oeste digitado positivo. Já
`one_minute_out` convertia de volta com o sinal oposto.

Com −23 no app, o Nariz saía 285° M em vez de 330° M, e a reta 1' fora–PS ficava 46°
(= 2 × 23°) fora do eixo de lançamento.

**Correção:** entradas e navegação usam `verdadeiro − declinação`, a mesma convenção das
demais conversões. N22 = +23 na planilha corresponde a −23 no app. O teste confirma que a
reta 1' fora–PS fica sobre o eixo (diferença ≤ 2,5°, que vem do arredondamento da proa a 5°).
Conferido com a planilha de Resende (`M19` 319°, `N22` 19): M31 340°, M32 160°,
M33 070°, M34 250°, M35 158°.

## 4. Sequência geodésica adotada

Todos os pontos são calculados por `Geodesic.WGS84.Direct` (distância em metros, azimute
verdadeiro), um após o outro:

1. Alvo → VA (direção média do velame).
2. Fim do VA → QL (direção média da queda livre).
3. Nariz: fim da QL → dispersão → arrasto (contra-azimute do VA) → **PS NARIZ**.
4. Cauda: fim da QL → arrasto (azimute do VA) → **PS CAUDA**.
5. Boca do Cone: fim da QL → margem (contra-azimute do VA) → ½ dispersão + arrasto em N27
   (**PS BC 1**) e em N25 (**PS BC 2**).

A medição por geodésica inversa em todas as retas dos KMZ gerados para o caso de teste deu
diferença máxima de 0,000 m em relação ao calculado e azimute dentro de 0,01°
(`medicao_kmz_caso_teste.md`).

## 5. Inconsistências mantidas (reproduzidas, não corrigidas em silêncio)

| # | Ponto | Comportamento mantido | Sugestão |
|---|---|---|---|
| 1 | `VA_Nariz!B27` contém `#REF!` | Altura mínima de retorno não implementada | Corrigir a referência na planilha antes de implementar |
| 2 | `HALO!M48` (direção da QL) sem ajuste > 360° | Reproduzido em `mean_wind` | Normalizar para [0°, 360°) |
| 3 | `HALO!M35` sem ajuste após aplicar a declinação | O app pode exibir valores > 360° (ex.: 380°) | Normalizar após a soma |
| 4 | Média aritmética das direções falha perto de 360°/0° (350° e 10° → 180°) | Mantido, com alerta na tela | Aplicar a regra do memento ("somar 360° nos ventos do 1º quadrante e, se necessário, subtrair 360° do resultado") ou usar média circular |
| 5 | Sinal da declinação: planilha soma W positivo; app usa W negativo | Fórmulas equivalentes (ver 3.4) | Escrever na planilha "W positivo" ao lado de N22 |
| 6 | **Margem Boca do Cone:** planilha `I32` × memento (0–999: 200; 1000–1499: 400; 1500–1999: 600 … +200 m a cada 500 m) | Planilha mantida | **Decisão do MSL.** No caso de teste, o memento daria 1000 m (Scorpion/Merlin) e 600 m (VP 300), contra 800/800/400 m da planilha |
| 7 | Arrasto da Cauda: docx diz "mesma direção da queda livre"; memento e KMZ de referência dizem "paralela ao VA, mesmo sentido" | Adotado: paralelo ao VA | Ajustar o texto do docx |
| 8 | Memento (Boca do Cone): "a partir da margem traço novamente o gráfico de queda livre" | Não implementado: o KMZ de referência não tem essa segunda QL | Confirmar com o MSL |

## 6. Observação operacional do caso de teste (para o MSL)

No **Nariz com VP 300**, VA + QL (≈ 2100 m) ≈ dispersão (2100 m), e o PS fica 321 m além
do alvo, a sotavento (142° V). Com Scorpion e Merlin, o PS fica a 174 m e a 359 m do alvo.

O app plota o que as fórmulas determinam e não aplica limite operacional. A viabilidade
(NB, I, tipo de lançamento) é decisão do MSL.

## 7. Limitações

- Testes executados em Python 3.13 / pandas 2.3.3 / Streamlit 1.51.0 / geographiclib 2.0.
  O `requirements.txt` fixa pandas 2.2.3 e Python 3.12: rode `python -m pytest -q` no seu
  ambiente.
- Os KMZ não foram abertos no Google Earth. A verificação foi feita por leitura do XML e
  geodésica inversa.
- A aba antiga "Calculadora dos Pontos de Controle" (KMZ de velame aberto em `app.py`) não
  foi alterada. Ela usa esfera de 6371 km, o estilo `#linhaAzul` não definido e uma tabela
  de aeronaves diferente de `DADOS`.
- Sessões abertas antes da atualização podem guardar valores congelados: recarregue a
  página (F5) depois de substituir os arquivos.
