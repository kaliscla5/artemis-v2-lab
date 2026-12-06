# STATISTICAL VALIDATION PROTOCOL — V2.4

Aucune validation ne vaut promotion. Aucun n de trades arbitraire « suffisant ».

---

## 1. Séparations

| Règle | Détail |
|-------|--------|
| Chronologique | Train → Val → Test par temps ; jamais shuffle i.i.d. rows |
| Group mint | Même mint ne traverse pas train/test |
| Anti-leak | Feature Store `as_of` uniquement (V2.3) |
| Overlap purge | Purger obs dont fenêtres labels se chevauchent |
| Embargo | `embargo_hours` **signé** ; si null → `LEAK_UNCHECKED` (pas de claim) |
| Walk-forward | Expanding ou rolling windows pré-enregistrées |
| Holdout prospectif | **Après** registre ; ≠ split interne Y* |
| Y1–Y81 | Dev only — **pas** nouveau holdout |

---

## 2. Missing & déséquilibre

- Missing = catégorie explicite / indicateur ; **pas** d’imputation d’outcomes.  
- Classes rares (extreme loss) : metrics recall/precision + **utilité $**, pas accuracy seule.  
- Rapport `availability` par feature (MODEL_CANDIDATE).

---

## 3. Incertitude

- IC sur E[PnL], win rate, extreme rate.  
- **Bootstrap cluster** par mint (et par era si besoin).  
- Ne pas traiter 19 858 midhold comme 19 858 n.  
- Correction multiplicités (Holm/BH) sur familles de tests pré-déclarées.

---

## 4. Expérience registry

Chaque run : `experiment_id`, hypothèse pré-enregistrée, features hash, labels hash, split spec, embargo, seed, metrics A/B/C/D, verdict `pass|fail|inconclusive`.

---

## 5. Comparaisons obligatoires

| ID | Référence |
|----|-----------|
| A | ARTEMIS V1 combo actuel (gelé) |
| B | Tirage aléatoire sous **mêmes** contraintes |
| C | Règles simples pré-enregistrées |
| D | Challenger prédictif |

Claim edge ⇔ D bat A **et** B **et** C sur métriques pré-enregistrées + IC + holdout prospectif.

---

## 6. Interdits de présentation

- Split chronologique interne ≠ validation prospective indépendante.  
- Hit-rate seul ≠ edge.  
- n=9 combo ≠ preuve.  
- Theoretical followup ≠ PnL exécuté.  
- Coverage field ≠ mean impact.
