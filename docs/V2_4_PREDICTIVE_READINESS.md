# V2.4 PREDICTIVE READINESS — préparation (conception V2.3)

**Aucun entraînement. Aucune optimisation stratégique. Aucun V2.4 démarré.**

Ce document dit ce qu’il faudrait pour des capacités prédictives futures, avec preuves d’échantillon et priorités économiques.

Légende faisabilité : **A** maintenant offline · **B** après MEM/FS · **C** données manquantes / $ · **D** interdit sans mandat (Phase 9 / live wire).

---

## 1. Capacités

### 1.1 Rug Prediction

| Item | Contenu |
|------|---------|
| Cible possible | `y = 1` si `sol_multiple ≤ 0.05` ou unsellable en &lt; H minutes (H à prereg) |
| Données dispo | midhold marks, closed reasons, m5 sells/buys t0, LAR |
| Manquant | holder/top1 fiables ; créateur history ; graph coordonné |
| n | closed démo state ~29 ; combo n=9 ; midhold rows ~18k mais **peu de mints uniques** (Y73 underpowered 1 mint historiquement) |
| Sur-ajustement | élevé si n&lt;100 rugs labellisés exec |
| Validation | WF temporel + sealed holdout ; pas CF reuse |
| Faisabilité | **B** (proxy) / **C** (on-chain) |
| Priorité | **P1** (valeur perte) |
| Coût | 0 offline ; RPC si on-chain |

Y81 REJECTED → ne pas relancer holders/top1 sans nouvelle data sealed.

### 1.2 Momentum Prediction

| Item | Contenu |
|------|---------|
| Cible | label_ret_5m (paper) **ou** Δsol_m court (exec) — **séparer** |
| Dispo | m5/m1, bsr, vol_over_liq, scorer features |
| Manquant | accélération tick-by-tick pré-entrée (scan cadence limitée) |
| n | exacts 5m lifetime **1231** (label_yield) ; exec closes ≪ |
| Surfit | élevé — Y5/Y7/Y74 ranking plats / REJECTED |
| Validation | nested WF ; artifact 310 intact comme baseline |
| Faisabilité | **A/B** paper · **C** exec court |
| Priorité | **P2** (frontière saturée entrée) |
| Coût | 0 |

### 1.3 Opportunity Ranking

| Item | Contenu |
|------|---------|
| Cible | rank acceptés par expected net exec |
| Dispo | p_logistic, antipump, combo caps |
| Manquant | ranking live prédictif (spearman −0.07 Y74) |
| n | paper antipump ~25–32 ; live underpowered |
| Surfit | très élevé (Y7, Y80 REJECTED) |
| Validation | vs random + sealed |
| Faisabilité | **C** claim · **B** infra scores |
| Priorité | **P3** jusqu’à n↑ |
| Coût | 0 |

### 1.4 Expected Net Return

| Item | Contenu |
|------|---------|
| Cible | `E[confirmed_pnl]` ou `E[sol_m−1]*size` avec haircut exec |
| Dispo | V2.1 confirmed_pnl ; audit haircut 0.85 **non signé** |
| Manquant | fees/slippage systématiques ; impact→fill mapping |
| n | fills exec modestes ; paper labels denses |
| Surfit | moyen si mélange paper/exec |
| Validation | calibration plots par ère |
| Faisabilité | **B** |
| Priorité | **P1** |
| Coût | 0 |

### 1.5 Exit Liquidity Prediction

| Item | Contenu |
|------|---------|
| Cible | P(unsellable \| t) ou sellable_frac&lt;0.05 in Δt |
| Dispo | midhold sellable_frac, impact, quote_status V2.2 |
| Manquant | profondeur multi-route hors Jupiter lite |
| n | midhold ~18k rows |
| Surfit | moyen |
| Validation | event study pre-rug |
| Faisabilité | **A/B** |
| Priorité | **P0/P1** (lié Y69/Y72) |
| Coût | 0 (hist) ; MARK RPM si live plus tard |

### 1.6 Market Regime Detection

| Item | Contenu |
|------|---------|
| Cible | régime {risk-on, toxic, thin} à partir de rates detect/refuse/dust |
| Dispo | obs_events counts ; refuse_counts |
| Manquant | définition stable prereg ; Y10 hours REJECTED |
| n | detect ~7k+ |
| Surfit | horaire / calendaire |
| Validation | régime → **contexte** seulement, pas gate auto |
| Faisabilité | **A** |
| Priorité | **P1** |
| Coût | 0 |

### 1.7 Smart Entry

| Item | Contenu |
|------|---------|
| Cible | policy π(accept\|signals) maximisant net exec |
| Dispo | demo_paper_allows + mémoire refusés |
| Manquant | sealed outcomes sur refusés exécutables |
| Statut | **changement stratégie** — **hors V2.3** ; Phase 9 / gates |
| Faisabilité | **D** |
| Priorité | différée |
| Coût | gouvernance |

### 1.8 Smart Exit

| Item | Contenu |
|------|---------|
| Cible | timing exit ≠ règles TP/SL/trail figées |
| Dispo | midhold series |
| Note | V2.2 orchestre marques **sans** changer règles ; V2.4 smart exit = mandat séparé |
| Faisabilité | **D** (règles) · **B** (features support) |
| Priorité | features P1 ; policy D |
| Coût | 0 features |

### 1.9 Adaptive Sizing

| Item | Contenu |
|------|---------|
| Cible | stake dynamique |
| Dispo | dual 10/22 VALIDATED paper Y9/Y56 |
| Note | retune sizing = **interdit** V2.3 ; flat-stake pending GO ops distinct |
| Faisabilité | **D** |
| Priorité | différée |
| Coût | — |

---

## 2. Matrice priorité économique

| Rang | Capacité / brique | Impact $ potentiel | Preuve | Faisabilité | Coût | Latence | Data n | Surfit | Dev time |
|------|-------------------|--------------------|-------|-------------|------|---------|--------|--------|----------|
| 1 | Opportunity Memory + FS as_of | structurel (tout le reste) | forte besoin | A | 0 | 0 | large refus | faible | M |
| 2 | Exit liquidity features | évite pertes rugs | Y69/Y72 | A | 0 | mark | 18k marks | moyen | S |
| 3 | Expected net return labels | calibre décisions | V2.1 | B | 0 | 0 | petit exec | moyen | S |
| 4 | Market regime offline | évite trader toxic | obs counts | A | 0 | 0 | 7k detect | moyen | S |
| 5 | Rug proxy t0 | filtre futur | partiel | B | 0 | 0 | petit exec | élevé | M |
| 6 | Momentum paper (no retune) | faible marge | saturé | A | 0 | 0 | 1231 exacts | élevé | S |
| 7 | Ranking ML | faible aujourd’hui | Y74− | C | 0 | 0 | underpowered | très élevé | L |
| 8 | Social X/Grok features | inconnu | Bearer absent | C | $ | haute | ~0 X | élevé | L |
| 9 | On-chain safety | faible/FP | Y81 | C | RPC | med | sparse | élevé | L |
| 10 | Smart entry/exit/sizing | élevé **si** prouvé | — | D | gov | — | — | — | XL |

---

## 3. Seuils d’honnêteté avant tout claim V2.4

1. `sealed_holdout.enabled=true` + APPROVALS signés (aujourd’hui **non**).
2. n exec minimum annoncé dans prereg (combo vise 40–60 ; actuel **9**).
3. Séparation paper label vs sol_multiple.
4. Pas de data-reuse CF comme GO.
5. Phase 9 / REAL = mandats distincts.

---

## 4. Ce que V2.3 doit livrer (après GO) pour débloquer V2.4

- MEM-01 + FS-01 + DQ-01 + REG-01 verts.
- Export lab des refusés avec outcomes théoriques **étiquetés**.
- Catalog regime metrics offline.
- Exit liquidity feature table versionnée.
- Checklist readiness datée — **sans** modèle entraîné.

V2.4 ne commence pas ici.
