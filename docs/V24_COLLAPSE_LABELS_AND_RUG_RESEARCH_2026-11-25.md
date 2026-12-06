# Collapse labels + recherche rug — 2026-11-25

LAB only · corpus `full_20261125` · REAL_ORDERS=no · Phase 9 interdite.  
Aucune mutation BASELINE/PAPER/lanceur. Légende **V** / **R** / **H**.

Implantation B : `artemis_data/collapse_labels.py` · registry C-RULE-ENR **REJECTED** · **110** tests OK (1 skipped).

---

## A. Complément autopsie (RO)

### A1. Timing — 11 collapses vs 19 survivants (**V**)

| Groupe | n | hold médiane | hold mean | hold min–max |
|--------|---|--------------|-----------|--------------|
| Survivants (`sol_m>0.05`) | 19 | **360 s** | 836 s | 14–2657 s |
| Collapses | 11 | — | — | 3.3–3448 s |

Survivants médiane sol_m **1.155**.

| Sym | FWD | entrée→effondrement (s) | âge entrée (s) | âge à effondrement (s) | hold (s) |
|-----|-----|-------------------------|----------------|------------------------|----------|
| 英伟达 | n | 76 | 106 | 182 | 75 |
| ANSEM | n | 371 | 118 | 488 | 369 |
| MEMEPLOYED | n | 5.1 | 142 | 148 | 5.1 |
| mihao | n | 555 | 72 | 627 | 554 |
| **HERMANO** | y | **5.3** | 77 | 82 | **3.3** |
| Holders | y | 254 | 59 | 313 | 256 |
| FIREFLY | y | 57 | 111 | 168 | 55 |
| CROCO | y | 280 | 83 | 363 | 279 |
| PEPE | y | 319 | 82 | 401 | 317 |
| ADYTUM | y | 3449 | 119 | 3568 | 3448 |
| MORNING | y | 138 | 97 | 235 | 136 |

**V** : collapses souvent **plus courts** que la médiane survivant (360 s), sauf ADYTUM (long hold puis GAP).  
**Incertitude** : n=11/19 — exploratoire.

### A2. HERMANO (**V** + **H**)

| Fait | Valeur |
|------|--------|
| Open→close | 3.29 s |
| `listed_multiple` | **1.0** · `entry_price == exit_price` (champ listed) |
| Fill SOL | `out/cost ≈ 0.00018` · reason `stop` |
| Midhold | **1 seul** tick à **+5.26 s** : `sol_m=0.000184`, `ok=true`, **impact≈0.94** |
| Obs events mint | **0** dans corpus |
| `buy_signature` | `None` |

**Lecture** : pas de preuve d’un mark pré-buy Jupiter sain puis rug mid-hold — le **1er mark est déjà collapse**.  
**H** : valeur exécutable Jupiter déjà nulle juste après l’achat (impact extrême) **ou** chemin listed ≠ Jupiter ; **pas** « quote midhold périmée de plusieurs minutes » (délai buy→1er tick ≈ 5 s).  
Label dérivé : **`collapse_at_entry`**.

---

## B. Implantation LAB (GO)

### B3. Labels dérivés (**V**, sources non mutées)

Module : `artemis_data/collapse_labels.py` (+ re-export `artemis_predict`).  
Définition unique : `DEFINITION` / seuil **0.05** / règle GAP vs HARD_STOP **0.65**.

| Label | Sens |
|-------|------|
| `collapse_gap` | prev>0.65 → curr≤0.05, 0 tick dans (0.05,0.65] |
| `collapse_slide` | ≥1 tick dans (0.05,0.65] |
| `collapse_no_mark` | collapse sans midhold (hold>8 s) |
| `collapse_at_entry` | 1er tick déjà ≤0.05, ou no-mark & hold≤8 s |
| `not_collapse` | sol_m>0.05 |

Sur corpus closed : **gap 9** · **at_entry 2** · not_collapse 19 · slide **0** (aligné autopsie).

### B4. C-RULE-ENR → **REJECTED**

`model_registry_v24` : status `REJECTED`, motif *« lit l'outcome »*.

### B5. Tests

**110** OK (skip PID) = 106 + P26–P29. BASELINE SHA inchangé.

---

## C. Conception seule (pas d’implémentation ops)

### C6. Économie combo — métrique pré-enregistrable (**V** chiffres / **H** modèle)

Forward `wired_at` n=**13** · collapse rate obs **7/13 ≈ 0.538**.

Bootstrap cluster par mint (500) — taux collapse : mean **0.53** · p05–p95 **[0.31, 0.77]**.  
PnL confirmed/proxy mean mint-boot : **−3.66** USD · IC **[−10.0, +3.2]** (couvre 0 → **pas** d’edge prouvé).

Survivants forward (n=6) : E[pnl]≈**+7.43** USD · collapses E≈**−13.43** USD.

Breakeven sous modèle linéaire (**H**)  
`E = (1−c)·E_s + c·E_c = 0` ⇒ `c* = E_s/(E_s−E_c) ≈ **0.356**`.  
Obs **c≈0.54 > c*** → combo sous eau **si** E_s/E_c stables (non prouvé hors sample).

**Métrique cible pré-enregistrable (proposition, non wired)** :

```
metric_id: combo_collapse_breakeven_gap
prereg:
  population: closed_at >= wired_at AND combo=p1_s28_larmax25k_buys85
  collapse: sol_multiple <= 0.05
  cluster: mint
  primary: c_obs - c_star(E_s, E_c)   # négatif = sous breakeven
  secondary: cluster_bootstrap mean PnL (p05,p95)
  embargo/holdout: required before claim
  NOT a BASELINE parameter change
```

### C7. Y81 + Y liés holders/dev/rug (**R** notes vault)

| Exp | Verdict | Données | Réutilisable ? |
|-----|---------|---------|----------------|
| **Y81** on-chain safety | **REJECTED** | A mint_controlled 0/6 no-op · B holders60 FP+biais post-rug · C top1 pas t0 | Leçon : pas retester holders **sans** feat t0 as_of ; `dev_bought>30%` déjà ON |
| Y80 ranking | REJECTED | TE/WF | — |
| Antipump / `dev_gt_30` | live refuse | refuse_counts | **Oui** comme baseline filtre V1 |
| probe_resale Jupiter | ON | honeypot/route | **Oui** infra exitabilité |
| ABSENT Y81 | — | lp_burn, top1 t0, helius DAS, creator-age, rugcheck API | Collecte nouvelle requise |

### C8. Inventaire features rug pré-entrée

| Feature | Corpus LAB | Calculable offline | Nouvelle collecte | Coût / réseau / secret / MARK |
|---------|------------|--------------------|-------------------|-------------------------------|
| âge token (`feat_snapshot.age_s`) | **oui** closed | oui | — | 0 |
| liquidité / m5 / bsr / vol | **oui** closed edge | oui | — | 0 |
| `p` paper | closed only | — | log @ detect | ops log, pas RPC |
| `m1_volume_usd` | clé null | non | runtime fix | 0 réseau si source déjà |
| `holder_share` | souvent null | non | obs t0 | API/Gecko ; pas secret ; **+OBS** pas MARK |
| top10 / top1 holders | absent t0 | non | RPC/Helius/DAS | **RPC** · quota · pas clé trading ; charge hors MARK |
| mint/freeze authority | absent | non | RPC | idem |
| part dev / creator wallet hist | partiel (`dev_bought` gate) | limité | indexing | RPC/indexer · coût élevé |
| état LP / burn | absent | non | API | réseau |
| bonding curve / migration | absent | non | pump API | réseau · budget SCAN/OBS |
| rugcheck API | absent | non | abo? | **éviter abo** sauf GO |

**Impact MARK** : features pré-entrée = **OBS/SCAN**, pas budget Jupiter MARK (réservé midhold/exit).

### C9. Collapse × âge × liquidité (**V** exploratoire)

Closed n=30, presque tous **âge 60–180 s** (28/30) → **hypothèse « plus âgé = moins de rugs » non testable** avec puissance actuelle (1 seul trade 180–600 s, 0 au-delà).

| Tranche liq | n | collapses | taux |
|-------------|---|-----------|------|
| 5–15k | 19 | 6 | 0.32 |
| 15–30k | 7 | 2 | 0.29 |
| 30k+ | 4 | 3 | **0.75** |

**H faible** : liq haute ≠ protection (n=4).  
Refuse/detect : `liquidity` présent, **`age_s` absent** sur sample obs (0/5001) → pas de joint refuse→âge pour élargir n sans nouvelle collecte.

---

## Distinction

| Contenu | Statut |
|---------|--------|
| Labels collapse + registry REJECTED + tests | **Implanté LAB** |
| GAP dominant, HERMANO at-entry | **V** autopsie |
| c_obs > c* breakeven | **Exploratoire** (n=13, IC PnL traverse 0) |
| Âge↑ ⇒ rugs↓ | **Non testable** aujourd’hui |
| Paramètres BASELINE | **Aucun proposé** |

---

## STOP
