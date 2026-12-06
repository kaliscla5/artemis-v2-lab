# EXECUTION TEST PLAN — V2.2

Aucun de ces tests n’est implanté. Après GO : `tests/test_exec_v22.py` + régression V2.1.

Horloge = entier `tick`. Un GET fictif consomme 1 jeton du flux. `http` = dicts en mémoire, jamais `requests`.

Seuils de vente du replay = launcher : `hard_stop=0.65`, `trail_arm=1.30`, `trail_drop=0.22`, `take_profit=2.0`. Copiés en constantes de fixture, **pas** lus depuis l’env live.

---

## 1. Régression V2.1 (obligatoire à chaque run)

```
python -m unittest tests.test_fin_books tests.test_lab_isolation
```

Critère : 28 OK, fichier `reports/unittest.txt`. Si rouge → **stop**, pas de V2.2.

---

## 2. Cas V2.2 (à écrire après GO)

Fixture commune sauf mention : 1 position `size_usd=10`, `cost_lamports=1e9`, `balance=1000`.

| ID | Cas | Construction | Attendu |
|----|-----|--------------|---------|
| E01 | Hausse rapide | ticks : sol_m 1.0 → 1.4 → 2.05 | `exit_signal=profit` au tick où multiple ≥ 2.0 ; A et B **même** raison (règle figée) |
| E02 | Chute rapide | 1.0 → 0.80 → 0.60 | `exit_signal=stop` dès multiple ≤ 0.65 ; pas de `confirmed_pnl` avant `fill_sim` avec `out_lamports` |
| E03 | Rug simulé | sol_m 1.2 puis `sellable=0` HTTP 400 | status `unsellable` ; `liq_cons=0` ; `confirmed_pnl is None` tant que pas de fill |
| E04 | Jupiter 429 | 2× status 429 puis ok 0.60 | retries ≤ 2 ; pendant 429 : `unpriced`, pas de perte confirmée ; après ok : stop si ≤ 0.65 |
| E05 | Gecko 429 | SCAN 429, MARK ok 0.60 | SCAN skip ; MARK s’exécute ; `exit_signal=stop` ; **SCAN ne bloque pas MARK** |
| E06 | Timeout | 1 timeout puis ok | 1 retry ; pas de `unsellable` |
| E07 | Cotation obsolète | mark ok à t=0, pas de refresh, t=31 (`STALE_SEC=30`) | `stale` ; `peak_cons` inchangé ; pas traité comme fill |
| E08 | Route partielle | sellable 40 %, out du morceau connu | `partial` ; B n’utilise pas l’échelle pour `equity_cons` ; `should_exit_multiple` testé à part sur le multiple **V1 scalé** pour l’équivalence de règle |
| E09 | Plusieurs positions | 3 bags : près SL, près TP, flat | ordre B : SL puis TP puis flat si budget MARK=2 ; la 3e = `budget_skip` 1 tick, pas une perte |
| E10 | Saturation requêtes | 10 opens, MARK=8 | 8 marks, 2 `starved_ticks` ; `unpriced` ≠ `confirmed_pnl` |
| E11 | Erreurs répétées | 3× 429, dernier sol_m connu 0.72 | `blind_near_stop` ; priorité max ; toujours `unpriced` |
| E12 | Invendable | HTTP 400 | comme E03 ; `quote_is_missing_route` vrai |
| E13 | Trailing armé | peak 1.35, multiple 1.05 | `exit_signal=repli` (giveback 0.22 depuis 1.35 → seuil 1.053) ; A et B même raison |
| E14 | Absence de cotation | pas de mark | `unpriced` ; pic cons gelé ; pas de SL déclenché **sur un 0 inventé** |
| E15 | Préservation stratégique | grille identique A vs B sur 20 ticks **sans** 429 ni budget serré | `exit_signal` identique tick pour tick ; si divergence → FAIL (V2.2 a changé la stratégie) |
| E16 | BASELINE immuable | SHA avant/après suite | égal `a66e94a7…` |
| E17 | Pas d’ordre réel | grep + firewall : aucun `swap_tx` / `send(` dans `artemis_exec` ; `shadow_only` | PASS |

E15 est le **garde-fou** : V2.2 n’introduit une différence que sous stress (429, budget, stale). Hors stress, B ≡ A.

---

## 3. Isolation / firewall (ISO-01)

| ID | Cas | Attendu |
|----|-----|---------|
| I10 | `Path(bot-pc/logs/demo_state.json).write_text` pendant setUp firewall | `LabWriteForbidden`, fichier live inchangé |
| I11 | `open(baseline, 'w')` | idem |
| I12 | aucun socket | `socket.socket` → AssertionError |

Les tests I01–I09 V2.1 restent.

---

## 4. Autopsie

| ID | Cas | Attendu |
|----|-----|---------|
| A01 | E04 | événements `retry_scheduled` ×≤2, puis `mark_ok` ; `kind=executed` seulement sur fill avec `out_lamports` |
| A02 | champ théorique | un rapport qui pose `kind=executed` sur un prix sans fill → FAIL |

---

## 5. Critères de lot

- V2.1 28 OK.
- E01–E17 + I10–I12 + A01–A02 verts, sortie dans `reports/v22_unittest.txt`.
- E15 PASS (stratégie préservée hors stress).
- BASELINE SHA identique.
- PID demo lu, non tué.
- Zéro fichier nouveau sous `bot-pc`.

Aucun chiffre de PnL « amélioré » n’est un critère d’acceptation de ce lot. Le benchmark (§ protocole) est **diagnostic**.
