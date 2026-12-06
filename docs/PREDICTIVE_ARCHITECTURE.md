# PREDICTIVE ARCHITECTURE — ARTEMIS V2.4 (conception)

Architecture **modulaire LAB-only**. Aucun branchement PAPER/BASELINE. Aucun train dans cette mission.

---

## 1. Principes

1. Décisions financières = **règles déterministes + protections** (V1 inchangé).
2. Modèles = **shadow** uniquement jusqu’à GO humain + Phase 9 (interdite ici).
3. LLM / autonomie **ne peuvent pas** contourner gates, sizing, combo, protections.
4. ISO-01 + isolation LAB ; ISO-02 non résolu → pas d’opération non garantie non-mutation BASELINE.
5. Pas de promotion automatique.

---

## 2. Couches

```
[Sources RO] obs / midhold / closed / score_obs
      ↓
[Feature Store as_of]  artemis_data.feature_store   (V2.3)
      ↓
[Label Store]          financial + liq + theoretical (V2.1/V2.3)
      ↓
[Train Offline LAB]    ← GO futur ; jamais paper write
      ↓
[Validation]           STATISTICAL_VALIDATION_PROTOCOL
      ↓
[Model Registry]       MODEL_CANDIDATE_REGISTRY + version + hash
      ↓
[Shadow Predictions]   logs LAB only
      ↓
[Champion/Challenger]  compare A/B/C/D metrics
      ↓
[Drift Monitor]        regime + feature PSI (descriptif)
      ↓
[Human Gate]           seul chemin vers éventuelle Phase 9
```

---

## 3. Composants réutilisables (déjà en LAB)

| Module | Rôle V2.4 |
|--------|-----------|
| `artemis_fin` | confirmed_pnl, books, fees/slip |
| `artemis_exec` | should_exit frozen, MARK/SCAN budgets (sim) |
| `artemis_data.inventory` | volumes / provenance |
| `artemis_data.memory` | Opportunity Memory |
| `artemis_data.feature_store` | as_of anti-leak |
| `artemis_data.labels` | financial / theoretical / midhold |
| `artemis_data.liquidity` | classify midhold |
| `artemis_data.regime` | descriptive eras |
| `artemis_data.dq` / `registry` | qualité + expériences |

---

## 4. Nouveaux composants (tickets — pas implantés)

| ID | Composant | Responsabilité |
|----|-----------|----------------|
| P-FS | `predictive/features/` | Feature contracts + availability report |
| P-LB | `predictive/labels/` | Rug / ENR / ranking labels reproductibles |
| P-TR | `predictive/train/` | Offline train hooks (disabled by default) |
| P-VAL | `predictive/validate/` | Walk-forward, embargo, cluster bootstrap |
| P-REG | `predictive/registry/` | Model cards + challenger logs |
| P-SH | `predictive/shadow/` | Write predictions → LAB jsonl only |
| P-DR | `predictive/drift/` | Feature/label drift reports |
| P-FW | `predictive/firewall/` | Assert no write outside LAB ; no REAL_ORDERS |

---

## 5. Contrats de variables

- **Pre-buy** : uniquement champs présents à `detect_ts` / `refuse_ts` (as_of).
- **Hold** : midhold marks avec `ts_mark ≥ open_ts`.
- Interdit : reconstruire `p`, volume, ou outcome à partir d’info post-décision.
- Missing = `null` explicite + `availability` flag.

---

## 6. Rollback & reproductibilité

- PIN + SHA256 features/labels/model artifact.
- `experiment_id` obligatoire (DQ registry).
- Rollback = désactiver shadow candidate ; **jamais** toucher V1.

---

## 7. LLM boundary

LLM peut : proposer hypothèses, résumer drift, rédiger tickets.  
LLM ne peut pas : signer promotion, changer sizing/filtres/gates, appeler API trading, lire secrets.
