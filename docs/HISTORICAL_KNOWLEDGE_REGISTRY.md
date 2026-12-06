# HISTORICAL KNOWLEDGE REGISTRY — Y1–Y81 → V2.4

Registre de **réutilisation**, pas de rejeu. Une hypothèse rejetée n’est pas « impossible » ; elle exige une **justification nouvelle** avant retest.

Sources : `cerveau/memecoin-pc.md`, skills `memecoin-pc` / `artemis-audit-f03`, FULL KNOWLEDGE TRANSFER, rapports Y*, V2.1–V2.3 LAB.

---

## A. Réutilisable tel quel (preuves)

| ID | Hypothèse | Données | Résultat | n / conditions | Sur-ajustement | Limites | Utilité V2.4 |
|----|-----------|---------|----------|----------------|----------------|---------|--------------|
| Y67–Y72 | Dual trail/TP/expire | paper live | Dual net > base ; **combo n=9** mean_sol_m **0.8543** | n=9 · post-wired | **élevé** (n faible) | underpowered | Baseline champion A — **ne pas retoucher V1** |
| Y74 | paper_p filtre | closed + p | **Négatif / insuffisant** | closed démo | — | p absente sur refuses | **Ne pas** prioriser ranking-p |
| Y75–Y81 | Fresh v3 / gates | paper | Stack gates OK ; dual encore ON | era v3 | moyen | era-specific | Ère de validité pour split |
| Impact midhold | Impact ≈96% | midhold | **Réinterprété** : coverage field ~96%, pas mean | 19k rows | faux positif historique | dépendance mint | Labels liq V2.3 |
| V2.1 | Books / confirmed_pnl | LAB | 28/28 | fixtures | — | LAB only | Labels ENR |
| V2.2 | MARK/SCAN/exit | LAB | 30/30 · E15 A≡B | fixtures | — | pas Phase 9 | Features exit |
| V2.3 | Memory / FS / DQ / regime / liq | LAB | 23/23 · suite 81/81 | snap 400 | — | theoretical 0 | Infra features |

---

## B. Échecs / insuffisants (ne pas rejouer sans nouvelle preuve)

| ID | Pourquoi | Nouvelle justification requise |
|----|----------|--------------------------------|
| paper_p comme edge primaire | Y74 négatif ; p absente hors closed | Collecte p@detect + n>>30 + sealed holdout |
| m1_volume_usd | toujours null | Fix runtime logging (hors V2.4 train) |
| Theoretical refuse@snap | 429 + sampling + base_before | Copie full + followups OK + embargo |
| « 18k midhold i.i.d. » | 67 mints | Cluster/bootstrap mint |
| Claims combo n=9 = preuve edge | underpowered | Holdout prospectif indépendant post-registre |

---

## C. À revalider (pas rejeter, pas promouvoir)

| Thème | État | Protocole |
|-------|------|-----------|
| Smart exit / trail | Live dual ON ; V2.2 frozen logic | LAB counterfactual only |
| Anti-rug / unsellable | midhold dust/impact | Labels V2.3 + cluster mint |
| Regime / quality | V2.3 REGIME descriptive | Pas de filtre ops |
| Social / on-chain enrichi | couverture faible snapshot | Mesurer couverture full avant modèle |
| Adaptive sizing | interdit V2.4 | Interface V2.5 seulement |

---

## D. Données déjà « brûlées » Y1–Y81

Toutes fenêtres paper/closed/midhold utilisées dans Y* = **dev set**.  
Registre V2.4 : `y_windows_used: true` → exclusion holdout prospectif.

---

## E. Règle de retest

```
IF hyp historically rejected AND no new data/feature/label:
  FORBID retest
ELSE:
  pre-register → embargo → walk-forward → compare A/B/C
```
