# FINANCIAL EDGE RESEARCH PLAN — V2.4

Objectif : **découvrir / mesurer** un avantage net — pas la sophistication.  
Aucune optimisation stratégique opérationnelle dans cette mission.

---

## 1. Objectifs économiques (ordre de priorité)

1. Maximiser rendement net attendu  
2. Réduire pertes évitables  
3. Réduire pertes extrêmes / invendables  
4. Préserver gains réalisables  
5. Améliorer sélection d’opportunités  
6. Réduire drawdowns  
7. Identifier régimes où la stratégie **marche vraiment**

---

## 2. Axes candidats — scoring

Critères : data dispo · label quality · n indépendant · impact $ · preuve · coût · complexité · overfit · faisabilité.

| Axe | Data | Labels | n ind. | Impact | Preuve | Faisabilité | Priorité |
|-----|------|--------|--------|--------|--------|-------------|----------|
| **Exit liquidity / extreme loss** | midhold 19k / 67 mints | V2.3 liq | ~67 | **élevé** | coverage impact OK | **élevée** | **P1** |
| **Expected Net Return (ENR)** | closed 30 + combo 9 | V2.1 confirmed | faible | élevé | labels OK | moyenne (n) | **P2** |
| **Regime / opportunity quality** | obs 25k + eras | descriptive | ères | moyen | V2.3 | élevée (descriptif) | **P3** |
| Rug binary classic | partiel | à définir | ? | élevé | faible | bloquée partiel | deferred |
| Opportunity ranking ML | paper_p absente refuses | Y74 − | — | — | négatif | **basse** | not P1 |
| Social/on-chain | couverture faible | — | — | — | — | basse | collect first |
| Adaptive sizing | interdit | — | — | — | — | **interdit V2.4** | V2.5 iface |

### Trois axes prioritaires (max)

1. **P1 — Liquidity / unsellable / extreme loss (hold-time)**  
2. **P2 — Expected Net Return engine (distribution, pas seul hit-rate)**  
3. **P3 — Market regime & opportunity-quality monitoring (descriptif)**  

Si GO data copy échoue → **blocage** : plan de collecte (section 8).

---

## 3. Rug prediction (faisabilité)

### Définitions labels (reproductibles)

| Label | Définition | Timing |
|-------|------------|--------|
| `rug_confirmed` | signal on-chain explicite **si logué** ; sinon **inconnu** | post |
| `no_exit_route` | midhold quote fail / route absente répété | hold |
| `extreme_loss` | confirmed_pnl ≤ seuil pré-enregistré (ex. −80% net) | close |
| `outcome_unknown` | données insuffisantes | — |

Ne **pas** fusionner ces 4 en un seul « rug » flou.

### Variables pre-buy vs hold

| Pre-buy (as_of detect) | Hold (midhold) |
|------------------------|----------------|
| liquidité initiale (si loguée) | Δ liquidité, impact_pct |
| âge token (si dispo) | âge depuis open |
| volume (si non-null) | volume path |
| imbalance buy/sell (si dispo) | concentration ventes |
| momentum proxy détect | momentum path |
| route sortie estimée | route disparue |

**Disponibilité réelle** : `m1_volume_usd` = null ; social/on-chain snapshot faible ; midhold impact **disponible**.  
→ Premier moteur rug = **proxy extreme_loss + no_exit_route** sur midhold/closed, pas un classifieur « rug Twitter ».

---

## 4. Expected Net Return engine

\[
ENR = P(win)·E[gain|win] + P(loss)·E[loss|loss] + P(tot)·E[tot] - E[fees] - E[slip] - E[impact] - P(unsellable)·E[cost|unsell]
\]

- Distinguer : **théorique** (followup) · **proxy** · **simulé** · **exécuté confirmé** (V2.1).  
- Préférer **distribution** (quantiles) au seul hit-rate.  
- Hit-rate élevé ≠ edge.  
- Labels : `confirmed_pnl`, dust, midhold classify ; theoretical = counterfactual annoté.

**Faisabilité** : conception + offline estimate sur closed OK ; claim edge **interdit** tant que n indépendant / holdout insuffisants.

---

## 5. Opportunity ranking

Comparer **uniquement en LAB** :

| Approche | Statut |
|----------|--------|
| Règles simples pré-enregistrées | **baseline C** |
| Scores pondérés | OK si features as_of |
| Logistique / régularisée | si n & features |
| Arbres peu complexes | si justifié |
| Gradient boosting | **seulement** si data le justifie (aujourd’hui : non) |

Ancrages : **A** combo V1 · **B** random sous contraintes · **C** règles simples · **D** challengers.  
Y74 / paper_p : ranking-p **déprioritisé**.

---

## 6. Liquidity intelligence

Anticiper (LAB) : dégradation liq · disparition route · hausse impact · invendabilité · perte valeur exécutable.  
Données : midhold.  
**Dépendance** : cluster par mint ; 18k rows ≠ 18k exemples.

---

## 7. Momentum & regime

Étudier (descriptif) : accélération achats · pression vendeuse · persistance · essoufflement · vol · régimes fav/défav · qualité opportunités.  
Distinguer **vrai marché** vs **couverture API / fréquence / 429**.  
**Aucun nouveau filtre opérationnel.**

---

## 8. Strategy Research Engine (cadre)

Candidats futurs LAB-only : Smart Entry · Smart Exit · Ranking · Anti-rug · Regime · Adaptive Sizing · sélection dynamique.  
V1 rules **frozen**.  
Promesses : selon **preuves**, pas upside théorique.

---

## 9. Métriques financières (obligatoires)

PnL net · mean/median return · E[trade] · profit factor · max DD · extreme loss rate · unsellable rate · risk-adjusted · coût ops · sensibilité fees/slip · stabilité périodes · concentration gains · dépendance top trades · incertitude (CI/bootstrap cluster).

**Pas d’avantage déclaré** sans A/B/C/D valide.

---

## 10. Plan de collecte si data insuffisante

1. GO humain copie corpus RO (FULL_DATASET_READINESS §6).  
2. Fix logging : `p` @ detect (hors train) ; peupler ou retirer `m1_volume_usd`.  
3. Suivre followups hors 429 / backoff.  
4. Sealed holdout post-registre.  
5. Ne forcer aucun modèle.
