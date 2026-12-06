# DATA QUALITY ARCHITECTURE — V2.3 (conception)

Architecture proposée pour la qualité et la résilience des données **dans le LAB**.  
Réutilise V2.1 classification et V2.2 budgets / retry. Aucune implémentation dans ce lot.

---

## 1. Principes

1. **MARK ≻ SCAN ≻ OBS** — saturation collecte ne bloque pas surveillance (BUD-01).
2. Temporaire ≠ perte confirmée (V2.1 / RES-01).
3. Stale ≠ fill ; unpriced gèle pic conservateur.
4. Faits vs contre-factuels étiquetés (autopsy).
5. Données historiques **non mutées** — copies / vues lab seulement.
6. ISO-01 ouvert ; pas d’ACL Windows auto.

---

## 2. Couches

```text
[sources historiques RO / fixtures]
        |
        v
 ingest_lab (copie as_of, jamais write bot-pc)
        |
        +-- schema_validate
        +-- dedup (event_id / mint+ts)
        +-- clock_normalize (ts unix / iso → float)
        |
        v
 quality_gate  -- status: ok | stale | missing | conflict | duplicate | rate_limited
        |
        +-- feature_materialize (derived, versionné)
        |
        v
 feature_store  +  opportunity_memory
        |
        X  network GET live   INTERDIT en V2.3 tests
        X  train ops / Phase 9
```

---

## 3. Gestion des incidents (mapping)

| Incident | Détection | Action lab | Livre / mémoire |
|----------|-----------|------------|-----------------|
| HTTP 429 SCAN | status / script | skip SCAN ; MARK continue ; cooldown | event `rate_limited` |
| HTTP 429 MARK | V2.2 class | retry ≤2 ; unpriced | pas confirmed_pnl |
| Timeout | kind=timeout | retry ≤1 | unpriced |
| Donnée périmée | age > STALE_SEC (30 hyp.) | status stale | peak_cons gelé |
| Missing field | null + `*_missing` | impute flag, pas 0 silencieux | quality score ↓ |
| Sources contradictoires | listed vs sol_m écart | flag `conflict` ; KPI = sol | ne pas moyenner |
| Duplication | même mint+ts+event | keep first / merge rule | dedup_count |
| Horodatage incohérent | closed_at < opened_at | reject row lab | quarantine |
| Panne temporaire | streak erreurs | blind_near_stop priorité | surveillance |
| Saturation budget | MARK exhausted | budget_skip | ≠ perte |
| Biais sélection | only accepted trades | Opportunity Memory inclut **refusés** | mandatory |

---

## 4. Budgets (héritage V2.2)

| Flux | Défaut lab | Bloqué par 429 Gecko ? |
|------|------------|-------------------------|
| MARK | 8 / tick | non |
| SCAN | 1 / tick | oui (lui seul) |
| OBS | 0 (followups off live) | — |

V2.3 offline : rejouer ces plafonds sur tapes ; ne pas augmenter RPM live.

---

## 5. Métriques qualité (dashboard lab)

| Métrique | Définition |
|----------|------------|
| `completeness` | 1 − missing_rate par champ as_of |
| `freshness_p50` | âge mark / detect |
| `conflict_rate` | % rows listed vs sol divergence > seuil doc |
| `dedup_rate` | % dropped |
| `exact_label_rate` | measured_on_time / exec (obs_quality) |
| `leak_test_pass` | tests FS anti-future |
| `baseline_sha_ok` | post-suite |

Preuves actuelles à brancher en lecture : `obs_quality_latest.md`, `ai_label_yield_latest.md` (exacts 1m/5m denses ; 15/30 fragiles).

---

## 6. Biais connus (à tracer, pas « corriger » en silence)

| Biais | Preuve | Mitigation conception |
|-------|--------|----------------------|
| Data-reuse CF | E11 / prereg | era_id + sealed holdout |
| Underpowered live | Y64–Y81 | n min avant claim |
| Path optimism | E10 | haircut / separate target |
| Obs OFF pendant combo | E28 | ne pas claim labels densifiés |
| Ranking plat | Y7/Y74 | ne pas prioriser ranking ML |
| X absent | Bearer false | features missing explicites |
| Selection on fills only | combo tracker | mémoire refusés |

---

## 7. Tests qualité obligatoires (après GO)

| ID | Cas | Attendu |
|----|-----|---------|
| Q01 | ingest refuse d’écrire bot-pc | LabWriteForbidden / SHA ok |
| Q02 | row future joinée à décision passée | REJECT leak |
| Q03 | 429 SCAN + mark ok | MARK traité |
| Q04 | duplicate event | 1 row |
| Q05 | closed_at < opened_at | quarantine |
| Q06 | theoretical px kind=executed | FAIL (autopsy) |
| Q07 | V2.1+V2.2 régression | 58 OK |

---

## 8. Isolation système (rappel ISO-02)

Documentée dans le plan V2.3 §1. Qualité ≠ isolation OS. Les tests Q01 ne remplacent pas un compte lab RO.
