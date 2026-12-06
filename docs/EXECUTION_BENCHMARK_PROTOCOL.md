# EXECUTION BENCHMARK PROTOCOL — V2.2

Diagnostic. **Pas** une preuve de rentabilité prospective. Données historiques (combo n=9, closed démo) = calibre des fixtures, pas un holdout live.

---

## 1. Moteurs comparés

| | A — V1 | B — V2.2 |
|---|--------|----------|
| Ordre des marks | FIFO `positions` | `priority.py` |
| Erreur Jupiter | `except Exception: None` | classificateur + retry borné |
| Budget | illimité dans le tick (comme live) | MARK/SCAN/OBS plafonnés |
| Règle de vente | `should_exit_multiple` | **la même fonction et les mêmes constantes** |
| Livre | proxy V1 | V2.1 `confirmed_pnl` + `equity_cons` |
| I/O | fixtures | fixtures |

Les deux reçoivent **la même** bande : liste `{tick, position_id, http_script, liq_script}`.

---

## 2. Bandes autorisées

1. **Synthétique déterministe** (principal) : scripts HTTP écrits à la main (429, 400, ok, timeout). C’est la bande des tests E*.
2. **Calibrage historique (lab)** : reconstitue *des formes* (cliff, dust, TP) à partir des 9 fills combo **déjà copiés** dans `fixtures/combo/fills.jsonl` (sol_m, size implicite via PnL). On n’appelle pas Gecko/Jupiter. On n’affirme pas que B aurait sauvé FIREFLY/CROCO.

Interdit : relire `bot-pc/logs/demo_state.json` comme input live du bench.

---

## 3. Métriques (par bande, A et B)

| Métrique | Définition | Unité |
|----------|------------|-------|
| `mark_latency_ticks` | ticks entre `need_mark` et `mark_ok`/`unsellable` | ticks |
| `exit_latency_ticks` | ticks entre premier `sol_m` qui **aurait** déclenché `should_exit_multiple` sur une cotation fraîche et le `exit_signal` effectif | ticks ; `null` si jamais de cotation fraîche |
| `stale_count` | marks classés `stale` | n |
| `missed_exit_hyp` | `exit_latency_ticks` > 0 alors qu’une cotation fraîche au tick T0 aurait déjà vendu | n ; **hypothèse** |
| `recovered_errors` | temporaires suivis d’un `mark_ok` avant give_up | n |
| `quotes_spent` | jetons MARK+SCAN consommés | n |
| `pnl_sim_net` | somme `confirmed_pnl_usd` des fills **simulés** (out+cost présents) | USD |
| `dd_sim_cost` | drawdown au coût (V1) | USD |
| `dd_sim_cons` | drawdown conservateur V2.1 (null si unpriced/stale) | USD ou null |
| `liq_cons_sum` | somme `liq_cons_usd` en fin de bande | USD |
| `starved_marks` | budget_skip | n |

`pnl_sim_net` de B > A **n’est pas** un GO. Si B < A hors stress, E15 aurait déjà dû échouer.

---

## 4. Protocole d’une run

1. Charger `fixtures/exec/tape_<id>.json`.
2. Instancier A et B avec le **même** `should_exit_multiple` importé depuis une **copie locale** `artemis_exec/exit_rules.py` extraite de `seed/real_exec.py` (fonction seule, pas `JupiterRpc`).
3. Avancer `tick = 0..T`.
4. Écrire `reports/bench_<id>.json` : métriques + hash de la tape + hash de `exit_rules.py`.
5. Ne pas toucher `bot-pc`.

Import autorisé : coller `should_exit_multiple` (≈ 30 lignes) dans le LAB pour ne pas importer `real_exec` (qui tire `requests` et des chemins `logs/`).

---

## 5. Bandes synthétiques minimales (après GO)

| Tape | Contenu | Question |
|------|---------|----------|
| `tape_cliff` | 1 bag, ok 1.2 puis 0.09 en 1 tick, 0×429 | latence stop A vs B (doit être 0/0 si quote ok) |
| `tape_429_then_rug` | 429×2 puis 400 unsellable | B récupère-t-il le 429 sans inventer une perte, puis classe unsellable ? |
| `tape_scan_starve` | Gecko 429 infini, Jupiter ok 0.60 | B vend-il quand même (MARK indépendant) ? |
| `tape_budget_10` | 10 bags, 1 près SL | B marque le SL en premier ? |
| `tape_trail_hot` | peak 1.4, giveback | même `repli` A et B |

---

## 6. Interprétations interdites

- « B est plus rentable donc on branche live. »
- « Un prix théorique à T0 aurait été fill. »
- « n=9 combo valide V2.2. »
- Utiliser `listed_multiple` comme KPI.

Autorisé : « sous cette tape, B a `recovered_errors=2` et `missed_exit_hyp=0` là où A a `unpriced` 3 ticks. »

---

## 7. GO live (hors mission)

Même si B gagne toutes les tapes : **aucun** branchement BASELINE, aucun changement `run_demo`, aucun processus marché. Mission distincte, mandats humains séparés.
