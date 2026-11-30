# Dispersão máxima admissível — modelo de apoio (validar com o MSL)

## 1. Fórmulas da planilha usadas (sem alteração)

- VA = (Δh/Vv) × (V − W) × 1,68781 × 0,3048 × 0,75 (`VA_Nariz!B26`)
- QL = 3 × V × (lançamento − comandamento)/1000
- Dispersão = NB × I × Vel Anv (`HALO!I28`); Boca do Cone: metade para cada lado
- Margem: `HALO!I32`; arrasto e velocidade: aba `DADOS`

## 2. Doutrina consultada

Não foi encontrado limite de dispersão nem de número de blocos.

- EB60-MT-34.405, Manual Técnico de Salto Livre, 2ª ed., 2016, item 8.3.1 e 8.3.2 (p. 8-5):
  o ponto de saída considera a dispersão dos saltadores; não define máximo.
- Mesmo manual, item 3.5.2 (p. A-3): no HAHO noturno, intervalo mínimo de 2 s entre
  saltadores. O app não aplica esse mínimo.
- Memento NOAA/QLVA (texto) e fórmulas da planilha consultadas: sem limite.
- Não consultados: ATP 3-18.11 (o download falhou), EB60-MT-34.403 e outros manuais.
  A busca no EB60-MT-34.405 foi textual; figuras não foram inspecionadas.

## 3. Modelo inferido

1. Cada saltador sai de um ponto ao longo do eixo de lançamento, do PS até o fim da dispersão.
2. Ponto de abertura = saída + arrasto no rumo da aeronave + deriva da QL.
3. Alcança o alvo quem **não abre a sotavento dele** e está a no máximo VA de distância.
   (Opção escolhida em 30/11/2026.)
4. Nariz e Cauda: **Dmax = VA**.
5. Boca do Cone: centro da linha de aberturas a (VA − margem) do alvo;
   **Dmax = 2 × √(VA² − (VA − margem)²)**. Se a margem passar do VA, Dmax = 0.
6. NBmax = floor(Dmax / (I × Vel)); Imax = Dmax / (NB × Vel), para baixo em passos de 0,5 s.

## 4. Premissas e limites

- O alcance VA vale em qualquer direção a barlavento, inclusive com vento cruzado.
- A dispersão é o intervalo entre o primeiro e o último saltador (NB × I × Vel, como na planilha).
- Usa os segmentos calculados; edições manuais no editor não entram.
- Tolerância geométrica de 1 m (composição de geodésicas).
- `HALO!I32` devolve margem 0 para VA ≥ 4000 m: nesse caso o modelo dá Dmax = 0 na
  Boca do Cone. O MSL deve revisar esse ponto.

## 5. Passo a passo — VP 300, Nariz, caso de teste

- Δh = 5500 − 1500 = 4000 ft; Vv = 23,69 × 1,68781 / 3,20 = 12,495 ft/s; tempo = 320,1 s
- W = (11 + 9 + 9 + 8 + 7)/5 = 8,8 kt
- VA = 320,1 × (23,69 − 8,8) × 1,68781 × 0,3048 × 0,75 = **1839,1 m = Dmax**
- NBmax (I = 3 s, 70 m/s) = floor(1839,1 / 210) = **8**
- Imax (NB = 10) = 1839,1 / 700 = 2,63 → **2,5 s**
- Planejado 10 × 3 × 70 = 2100 m: o primeiro saltador abre 2100 − 1839,1 = **261 m a sotavento**.

## 6. Caso de teste (I = 3 s para NBmax; NB = 10 para Imax; C-390)

| Paraquedas | Lançamento | Dmax (m) | NBmax | Imax (s) | 2100 m planejados |
|---|---|---|---|---|---|
| Scorpion 190 | Nariz / Cauda | 2303,5 | 10 | 3,0 | dentro |
| Scorpion 190 | Boca do Cone | 3490,3 | 16 | 4,5 | dentro |
| Merlin 260 | Nariz / Cauda | 2499,8 | 11 | 3,5 | dentro |
| Merlin 260 | Boca do Cone | 3665,9 | 17 | 5,0 | dentro |
| VP 300 | Nariz / Cauda | 1839,1 | 8 | 2,5 | **excede** |
| VP 300 | Boca do Cone | 2290,2 | 10 | 3,0 | dentro |

KMZ de referência de Resende (VA 1106 m, margem 400 m, dispersão 720 m): Dmax 1106 m
(Nariz/Cauda) e 1702,8 m (Boca do Cone); os 720 m são admissíveis.

## 7. Alterações

| Arquivo / função | Antes → depois |
|---|---|
| `calc_dkva.py`: `max_dispersion`, `max_blocks`, `max_interval`, `jumper_opening_points`, `opening_within_reach` | não existiam → modelo da seção 3 |
| `planning_ui.py`: `_render_max_dispersion` | não existia → 3 métricas, rótulo do modelo e alerta |
| `planning_ui.py`: cards de vento | "Vento médio (V/M)" → "Vento resultante", só magnético e kt |
| `planning_ui.py`: seletor de paraquedas | removido `index=` duplicado (aviso na tela) |
| `assets/estilo.css` | estilo dos dois cards de vento, para o texto não ser cortado |
| `app.py`: Zonas de Lançamento Rápidas | removidas Itograss, Skydive Cerrado e ZL COpEsp |
| `tests/` | `test_dispersao_maxima.py`, `test_tarefas_ui.py`, `test_dkva_ui.py` |
