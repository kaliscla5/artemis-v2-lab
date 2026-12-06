# MODEL CANDIDATE REGISTRY — V2.4

Registre **conception**. Aucun entraînement. Aucune promotion.

---

## 1. Baselines (non-ML)

| ID | Type | Description | Statut |
|----|------|-------------|--------|
| A-COMBO | V1 ops | Combo post-wired dual trail/TP | Champion ops — **intouchable** |
| B-RAND | random | Uniforme sous filtres V1 | Réf. chance |
| C-RULE-LIQ | règles | Seuils impact/route pré-enregistrés (LAB) | Challenger règles |
| C-RULE-ENR | règles | Seuil E[net] proxy simple | Challenger règles |

---

## 2. Challengers prédictifs (candidats futurs)

| ID | Famille | Inputs | Target | Justif. complexité | Bloqueur actuel |
|----|---------|--------|--------|--------------------|-----------------|
| D-LIQ-1 | règles / logistique simple | midhold as_of features | `no_exit_route` / `extreme_loss` | faible ; data midhold | n mints=67 ; pas holdout |
| D-ENR-1 | quantiles / régularisé | closed feats @ open | `confirmed_pnl` dist. | n=30 trop petit | n + paper_p scope |
| D-REG-1 | descriptif | regime tags V2.3 | qualité opp. | pas un modèle $ | descriptif only |
| D-RANK-ML | boosting | — | rank | **non justifié** | Y74 ; p missing |
| D-RUG-SOC | social | — | rug | — | couverture |

---

## 3. Availability matrix (synthèse)

| Feature | Pre-buy | Hold | Notes |
|---------|---------|------|-------|
| paper_p / p | **non** (events) | via closed edge | Y74 − |
| m1_volume_usd | key null | — | inutilisable |
| impact_pct | — | oui (~96% coverage) | cluster mint |
| followup chg | partiel | — | 429 bias |
| confirmed_pnl | — | close | V2.1 |
| sol_m midhold | — | oui | V2.3 liq fix |

---

## 4. Critères d’acceptation (futur GO train)

1. Pré-enregistrement hypothèse.  
2. Embargo signé.  
3. Bat A∩B∩C sur métriques $ + IC.  
4. Holdout prospectif indépendant de Y*.  
5. Shadow ≥ période pré-déclarée sans drift catastrophique.  
6. Validation humaine.  
7. REAL_ORDERS=no ; Phase 9 hors scope.

**Aujourd’hui** : aucun D-* n’est accepté.
