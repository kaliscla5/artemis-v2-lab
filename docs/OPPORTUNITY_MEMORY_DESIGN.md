# OPPORTUNITY MEMORY DESIGN — V2.3 (conception)

Objectif : mémoire structurée des opportunités **détectées**, **acceptées** et **refusées**, pour apprendre aussi de ce qui n’a pas été pris.

Ne confond **jamais** hausse théorique (label / listed / CF) et bénéfice réalisable (`sol_multiple` / `confirmed_pnl`).

---

## 1. Entité `Opportunity`

Clé : `opp_id = hash(mint, detect_ts, era_id)` (stable, dédoublonnable).

| Champ | Type | Obligatoire | Sens |
|-------|------|-------------|------|
| `opp_id` | str | oui | identité |
| `era_id` | str | oui | ex. combo_v1… / unknown |
| `mint` / `symbol` / `pair` | str | mint oui | identité marché |
| `detect_ts` | float | oui | première détection |
| `decision` | enum | oui | `detected` \| `refused` \| `accepted` \| `closed` |
| `refuse_reason` | str\|null | si refused | antipump, sells_cap, … |
| `signals_at_decision` | object | oui | snapshot **as_of ≤ decision_ts** seulement |
| `p_logistic` | float\|null | non | sizing signal |
| `stake_usd` | float\|null | si accepted | 10/22 |
| `feat_snapshot` | object\|null | non | Y75 |
| `outcome_exec` | object\|null | si closed | voir §3 |
| `outcome_theoretical` | object\|null | non | voir §4 — **kind=counterfactual** |
| `exit_liquidity` | object\|null | non | sellable_frac, unsellable, impact |
| `fees_usd` / `slippage_usd` | float\|null | non | null si inconnu |
| `missing` | list[str] | oui | champs absents explicites |
| `risk_flags` | list[str] | oui | rug_proxy, conflict_listed_sol, … |
| `provenance` | object | oui | source files, commit/pin, producer |

---

## 2. `signals_at_decision` (faits avant / à la décision)

Copie contrôlée du registry F001–F035 disponibles :

- liq, age, m5 buys/sells/vol/change, bsr, LAR, score, antipump_ok, combo caps evaluation, p, refuse path.

Interdit : tout followup `offset_sec > 0`, tout `sol_multiple` futur, tout path 120/180.

---

## 3. `outcome_exec` (réalisable)

Uniquement si fill / close paper avec preuves :

```text
sol_multiple, out_lamports, cost_lamports, size_usd,
closed_at, exit_reason,
confirmed_pnl_usd = V2.1 confirmed_pnl_usd(...)  # None si out/cost manquants
```

Si unsellable / pas de fill : `confirmed_pnl_usd = null` — **pas** 0 inventé.

---

## 4. `outcome_theoretical` (contre-factuel)

Pour **refusés** (et optionnellement acceptés) :

| Champ | kind | Règle |
|-------|------|-------|
| `label_ret_5m` | counterfactual | followup exact only |
| `path_sol_proxy` | counterfactual | si path mark — **hypothèse** |
| `listed_multiple_at_T` | counterfactual | jamais KPI |
| `executable_est` | counterfactual | si quote Jupiter hist. as_of ; sinon null |
| `gap_theo_vs_exec` | counterfactual | gap_kind forcé |

Tests : tout rapport `kind=executed` sur ces champs → FAIL (réuse AutopsyHonestyError).

---

## 5. Flux de peuplement (offline)

```text
obs_events detect  → Opportunity(decision=detected)
obs_events refuse  → update refused + reason
obs_events buy / state open → accepted + signals snapshot
obs_events close / state closed → outcome_exec
followups join as_of → outcome_theoretical (refusés + acceptés)
midhold marks → exit_liquidity time series (accepted only)
```

Sources live lues **en copie** vers LAB fixtures. Pas de mutation `obs_events` / `demo_state`.

Volumes indicatifs (session) : detect ~7.4k / refuse ~4.1k / buy ~137 / close ~122 sur 25k events — base déjà asymétrique : **beaucoup plus de refus que de fills**.

---

## 6. Requêtes analytiques cibles (V2.4, pas maintenant)

1. Taux de « refusés qui auraient eu label_ret_5m > X » **vs** taux exécutable estimé.
2. Refuse reasons les plus coûteuses (masse × upside théorique **étiqueté**).
3. Parmi acceptés : corrélation `signals_at_decision` ↔ `confirmed_pnl` (n insuffisant aujourd’hui).
4. Dust/rug : `sellable_frac` path avant close.

---

## 7. Séparation ères

- Combo post-`wired_at` = sample prospectif (meta n=9).
- Archive pré-v3 / CF books = `era_id` distinct, **non mélangeable** pour claim.
- Feature set version dans `provenance.feature_set_version`.

---

## 8. Critères d’acceptation MEM-01

- Schéma validé + fixtures synthétiques.
- ≥1 test : refused row sans `confirmed_pnl`.
- ≥1 test : theoretical mal labellisé executed → FAIL.
- ≥1 test : join followup avec `offset>0` avant decision_ts → REJECT.
- Régression 58 tests V2.1/V2.2.
- SHA BASELINE inchangé.
