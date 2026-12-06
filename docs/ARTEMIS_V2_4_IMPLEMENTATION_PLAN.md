# ARTEMIS V2.4 — IMPLEMENTATION PLAN (conception)

**Statut** : **LAB implanté** (GO 2026-11-25) · tickets V24-T0…T8 OK · **aucun entraînement** · **aucun claim edge**.  
**Scope** : Predictive Intelligence infra LAB.  
**Hors scope** : train réel · optimisation stratégie ops · V2.5 · Phase 9 · BASELINE/PAPER mutation.

REAL_ORDERS=**no**. ISO-02 **non résolu**.

---

## 1. Contexte

| Élément | État |
|---------|------|
| V2.1 Fin | implanté LAB · 28 tests |
| V2.2 Exec | implanté LAB · 30 tests · E15 A≡B |
| V2.3 Data | implanté LAB · 23 tests · suite **81/81** |
| Snapshot V2.3 | 400 events · **pas** corpus plein |
| Corpus live RO | obs **25 316** · midhold **19 858**/67 mints · closed **30** · combo **n=9** |

---

## 2. Protections (inchangées)

BASELINE/PAPER intouchables · LAB only · pas de secrets · pas d’API réelle · pas d’abo · pas de changement stratégie/sizing/combo/protections/gates · pas de branchement ops · pas de promo auto · pas de train cette mission.

---

## 3. Livrables conception (cette mission)

| Fichier | Rôle |
|---------|------|
| `FULL_DATASET_READINESS.md` | volumes, paper_p/m1/theoretical, protocole copie |
| `HISTORICAL_KNOWLEDGE_REGISTRY.md` | Y1–Y81 réutilisation |
| `PREDICTIVE_ARCHITECTURE.md` | modules shadow |
| `FINANCIAL_EDGE_RESEARCH_PLAN.md` | axes P1–P3 + rug/ENR/rank/liq/regime |
| `STATISTICAL_VALIDATION_PROTOCOL.md` | anti-leak / WF / holdout |
| `MODEL_CANDIDATE_REGISTRY.md` | A/B/C/D |
| `V2_5_AUTONOMY_INTERFACE.md` | contrat futur |
| ce plan | tickets + critères |

---

## 4. Diagnoses clés (preuves)

1. **`paper_p`** : absent des `obs_events` ; présent `closed.demo_edge.p` (30/30).  
2. **`m1_volume_usd`** : clé présente, **toujours null**.  
3. **Theoretical V2.3 = 0** : sampling + `http_429` (no_chg) + `base_before_refuse` ; plein corpus ~70/300 refuse joinables.  
4. Midhold : **dépendance mint** (67) — pas 18k i.i.d.  
5. Combo n=9 underpowered — pas un claim edge.

---

## 5. Priorisation (≤3 axes)

| # | Axe | Immédiatement réalisable ? |
|---|-----|----------------------------|
| **P1** | Liquidity / unsellable / extreme loss (hold) | **Oui** — infra labels + reports LAB (sans train claim) |
| **P2** | Expected Net Return (distribution) | **Partiel** — n closed faible ; besoin corpus GO + holdout |
| **P3** | Regime / opportunity quality (descriptif) | **Oui** — monitoring descriptif V2.3 |

**Non prioritaire** : ranking-ML / paper_p (Y74) · boosting · adaptive sizing.

**Si data insuffisante pour un modèle $** : ne pas forcer ; exécuter plan collecte (FULL_DATASET §6 + FINANCIAL_EDGE §10).

---

## 6. Tickets d’implémentation (post-GO seulement)

| Ticket | Contenu | Dépendance | Acceptation |
|--------|---------|------------|-------------|
| V24-T0 | GO humain + re-probe ISO-01 | — | probe OK · BASELINE hash stable |
| V24-T1 | Copie corpus RO + manifeste SHA256 | T0 + auth copie | bytes/n match inventory · no bot-pc write |
| V24-T2 | Feature availability report plein | T1 | paper_p/m1/impact documented |
| V24-T3 | Labels P1 (liq/extreme) + tests | T1 | reproductibles · as_of |
| V24-T4 | ENR estimator offline (no claim) | T3 | distribution + fees/slip fields |
| V24-T5 | Regime quality dashboard LAB | V2.3 | descriptif only |
| V24-T6 | Validation harness (WF/embargo/cluster) | T1 | protocol compliance tests |
| V24-T7 | Shadow predict stub → LAB jsonl | T4–T6 | firewall paths |
| V24-T8 | Model cards A/B/C/D empty train | T6 | registry schema |
| — | **Train réel** | GO **séparé** | hors V2.4 conception |

Réutilisable : `artemis_fin` · `artemis_exec` · `artemis_data.*` · tests 81/81.

---

## 7. Immédiat vs bloqué

| Capacité | Maintenant | Bloqué par |
|----------|------------|------------|
| Docs + architecture | ✅ | — |
| Inventory RO | ✅ | — |
| Labels P1 sur snapshot | partiel | n mints snap |
| Labels P1 plein | ⏳ | GO copie |
| Train / edge claim | ❌ | data + holdout + GO train |
| Branchement PAPER | ❌ | interdit |
| V2.5 autonomie | ❌ | mission suivante |

---

## 8. Tests (futurs, post-GO)

- Firewall : aucune écriture hors LAB.  
- Anti-leak feature store.  
- Cluster n_mints dans metrics.  
- Embargo null → fail claim.  
- Comparaison A/B/C présente dans report.  
- Suite existante 81/81 reste verte.

---

## 9. Critères d’acceptation conception V2.4

- [x] 8 docs LAB présents  
- [x] Volumes exacts documentés  
- [x] Diagnoses paper_p / m1 / theoretical  
- [x] ≤3 axes prioritaires  
- [x] Protocole stats + métriques $  
- [x] Interface V2.5 sans démarrage V2.5  
- [x] Aucun train / aucune copie corpus / aucune mutation BASELINE  

---

## 10. Implantation (GO exécuté)

| Ticket | Résultat |
|--------|----------|
| T0 | ISO-01 OK · BASELINE `a66e94a7…` stable |
| T1 | `fixtures/data/full_20261125/` + MANIFEST SHA256 |
| T2 | `reports/v24_feature_availability.json` |
| T3 | labels P1 + `v24_p1_labels.json` |
| T4 | ENR offline · `claim_allowed=false` |
| T5 | `v24_regime_dashboard.json` descriptif |
| T6 | harness + `v24_validation_smoke.json` |
| T7 | shadow stub → LAB jsonl only |
| T8 | 8 model cards · **0 trained** |

Suite : **106 tests OK** (1 skipped : demo PID 9396 déjà down, lock intact).  
REAL_ORDERS=no · Phase 9 interdite · ISO-02 non résolu · **pas de GO train**.
