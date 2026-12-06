# Autopsie dust / collapse — 2026-11-25

Lecture **exclusivement** LAB corpus `fixtures/data/full_20261125`.  
REAL_ORDERS=no · Phase 9 interdite · aucune mutation BASELINE/PAPER/lanceur.  
Données JSON : `reports/v24_dust_autopsy_2026-11-25.json`.  
Modules : `artemis_exec.exit_rules` / `autopsy` · constantes launcher figées (HARD_STOP=0.65, TRAIL_ARM=1.30, MIDHOLD_DUST=0.05).

Légende **V** / **R** / **H**.

---

## Périmètre (**V**)

| Ensemble | n | Définition |
|----------|---|------------|
| Closed corpus | 30 | `demo_closed_full.json` |
| Dust | **11** | `sol_multiple ≤ 0.05` (0.0 traité correctement) |
| Forward combo (`closed_at ≥ wired_at`) | **7** / 11 | watermark `2026-11-24T18:00:01Z` |

---

## Synthèse classification (**V**)

Définitions opérationnelles (cette autopsie) :

- **GAP** = tick midhold avec `sol_m > 0.65` immédiatement suivi d’un tick `sol_m ≤ 0.05`, **sans** tick observé dans `(0.05, 0.65]`.
- **SLIDE** = ≥1 tick observé dans `(0.05, 0.65]` avant close.
- **NO_MIDHOLD** = aucun mark midhold dans `[open, close]`.
- **ALREADY_DUST_OR_FIRST_TICK** = premier (seul) tick déjà ≤ 0.05.

| Classe | All dust (11) | Forward (7) |
|--------|---------------|-------------|
| **GAP** | **9** | **6** |
| **SLIDE** | **0** | **0** |
| NO_MIDHOLD | 1 (MEMEPLOYED) | 0 |
| ALREADY_DUST_OR_FIRST_TICK | 1 (HERMANO, 1 tick) | 1 |

**Incertitude** : n=11 (7 forward) — IC larges ; midhold = sous-échantillon des marks Jupiter logués (pas preuve d’absence totale de quote live non loguée). **H** : un tick intermédiaire non journalisé pourrait reclasse un GAP en SLIDE.

**Intervalle de cotation midhold pendant hold** (**V**, 2267 Δt) : médiane **1.77 s** · p90 **4.38 s** · max **12.23 s**.

---

## Constantes de décision citées (**V**)

```13:20:artemis-v2-lab/artemis_exec/exit_rules.py
HARD_STOP = 0.65
TRAIL_ARM = 1.30
TRAIL_DROP = 0.22
...
MIDHOLD_DUST_SOL_M = 0.05
```

```53:58:artemis-v2-lab/artemis_exec/exit_rules.py
    if multiple <= hard_stop:
        return "stop", peak
    if peak >= trail_arm and multiple <= peak * (1.0 - trail_drop):
        return "repli", peak
```

`midhold_emergency_reason` → `midhold_dust` si `sol_m ≤ 0.05` sur mark.

---

## Par trade (résumé)

### Forward combo dust (7)

| Sym | Classe | ticks | peak | trail armé | GAP dt (s) | prev→curr sol_m | hold (s) | reason | âge entrée→collapse (s) |
|-----|--------|------:|-----:|:----------:|----------:|-----------------|---------:|--------|-------------------------|
| HERMANO | ALREADY_DUST | 1 | 1.00 | non | — | (seul) 0.0002 | 3.3 | stop | ≈3.3 |
| Holders | GAP | 123 | 1.48 | **oui** | **0.67** | 1.48→0.0 | 256 | stop | ≈254 |
| FIREFLY | GAP | 12 | 1.19 | non | 1.87 | 0.98→0.0007 | 55 | stop | ≈55 |
| CROCO | GAP | 78 | 1.14 | non | **10.5** | 1.12→0.0 | 279 | stop | ≈279 |
| PEPE | GAP | 72 | 1.17 | non | 3.74 | 1.16→0.0 | 317 | stop | ≈317 |
| ADYTUM | GAP | 1386 | 1.31 | **oui** | 2.15 | 1.30→0.0003 | 3448 | stop | ≈3449 |
| MORNING | GAP | 41 | 1.07 | non | 2.53 | 1.06→0.0002 | 136 | stop | ≈136 |

### Pré-wire (4)

| Sym | Classe | ticks | peak | trail armé | GAP dt | reason | hold |
|-----|--------|------:|-----:|:----------:|-------:|--------|-----:|
| 英伟达 | GAP | 51 | 1.07 | non | 1.87 | midhold_dust | 75 |
| ANSEM | GAP | 163 | 1.24 | non | 2.59 | stop | 369 |
| MEMEPLOYED | NO_MIDHOLD | 0 | 1.0 | — | — | stop | 5.1 |
| mihao | GAP | 350 | 1.53 | **oui** | 1.67 | midhold_dust | 554 |

Timelines complètes (ts, sol_m, impact, sellable_frac, ok, dt) : JSON `refined_trades[].timeline_*` / rapport initial `trades[].timeline_compact`.

---

## Trailing (**V**)

- Armé (peak ticks ≥ 1.30) : **mihao, Holders, ADYTUM** (3/11).
- **Aucun** tick avec `would_exit == "repli"` avant le gap : la chute saute directement sous 0.05 ; le corridor de trail (`peak×(1−drop)`, drop 0.22 ou 0.12 si peak≥2) **n’est jamais coté**.
- Donc : trailing armé ≠ trailing déclenché sur la série midhold.

---

## Point 4 — SLIDE / pourquoi pas vendu plus tôt

**SLIDE = 0** sur ce corpus midhold → pas de cas « tick dans (0.05, 0.65] ignoré ».

Pour les **GAP** (**V**) :

1. Premier tick `sol_m ≤ 0.65` = **même tick** que premier `≤ 0.05` (bande intermédiaire absente du log).
2. À ce tick, `should_exit_multiple` / `decide_exit` renvoie **`stop`** ; `midhold_emergency_reason` renvoie **`midhold_dust`**.
3. Close observée = `stop` ou `midhold_dust` → la sortie **a** lieu sur/après l’effondrement observé, pas un refus de vendre sur un SLIDE.
4. Latence close − premier tick dust : typiquement **&lt; 2–3 s** (ordre de grandeur cycle open **H** `DEMO_CYCLE_SLEEP_OPEN=1` + intervalle quote).
5. **Pas** d’évidence midhold de blocage budget/priorité/retry sur un tick stop « doux » : ce tick n’existe pas dans le journal.

**H** (non prouvée ici) : quote live utilisée pour l’exit parfois hors jsonl ; ou gap économique vrai entre deux probes ~0.7–10 s.

### PnL contrefactuel (**H**, pas un edge)

Hypothèse `fill_sim` : `out = cost_lamports × sol_m` au **premier** tick midhold `sol_m ≤ 0.65` (déjà ≈ 0).

| Agrégat | USD |
|---------|-----|
| Σ PnL CF (trades avec tick ≤0.65) | ≈ **−40.00** |
| Σ PnL actual confirmed | ≈ **−40.00** |
| Δ CF − actual | ≈ **0.00** |

**V** : contrefactuel ≈ réalisé parce que le premier tick sous seuil **est déjà dust**. Aucun claim d’edge.

---

## Peak / stop / close (règle commune, **V**)

Pour chaque GAP avec ticks :

1. Peak = max `sol_m` midhold (souvent 1.07–1.53) ; ts au premier max.
2. Premier tick ≥ 1.30 = arm trail (si peak le permet).
3. Premier tick ≤ 0.65 = **identique** premier tick ≤ 0.05.
4. Tick de close ≈ dernier midhold (sol_m déjà dust) + fill `out_lamports` poussière.

Âge token à l’effondrement : `feat_snapshot.age_s` (entrée) + (ts_collapse − opened) quand dispo — voir JSON ; holds de **3 s** (HERMANO) à **~57 min** (ADYTUM).

---

## Propositions **non implantées**

### Définition unique « dust/collapse » (proposition)

> **collapse** = fill avec `out/cost ≤ 0.05` **ou** urgence midhold `midhold_dust` / `midhold_unsellable` menant à un fill ≤ 0.05.  
> Sous-types journalisés : `collapse_gap` (pas de tick dans (0.05, 0.65]) · `collapse_slide` (≥1 tick dans la bande) · `collapse_no_mark`.

Label de sortie **distinct** de `stop` générique — **ne pas** confondre un hard-stop à 0.64 avec un collapse à ≈0.

### C-RULE-ENR

**Proposition de statut : REJECTED** — la règle lit le label d’outcome closed (`extreme_loss`), ce n’est pas une prédiction pré-entrée.  
**Registry non modifié** (lecture seule / pas d’écriture registry dans cette mission au-delà du rapport).

---

## Non-objectifs respectés

- Aucun changement de paramètre BASELINE / PAPER / lanceur.  
- Aucun restart.  
- Aucun réseau.  
- Aucun entraînement.  
- Contrefactuel marqué **hypothèse**, `edge_claim=false`.

---

## STOP

Autopsie terminée. Attendre instruction humaine pour toute suite (labels, tests, ou GO distinct).
