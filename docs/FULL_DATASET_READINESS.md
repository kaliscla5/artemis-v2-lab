# FULL DATASET READINESS — V2.4 (conception)

Mesures **lecture seule** 2026-11-25. Aucune copie corpus complète. Aucune mutation `bot-pc`.

ISO-01 probe OK · BASELINE `a66e94a7…` · PID PAPER **9396** vivant · ISO-02 **non résolu**.

---

## 1. Volumes exacts (sources live vs snapshot V2.3)

| Source | Bytes | Lignes / n | Tokens uniques | Dans LAB snapshot V2.3 |
|--------|-------|------------|----------------|-------------------------|
| `logs/obs_events.jsonl` | 24 735 272 | **25 316** | **4 246** | 400 events (80/type) |
| `logs/jupiter_midhold_marks.jsonl` | 8 953 510 | **19 858** | **67** | 400 rows / 6 mints |
| `logs/score_observations.jsonl` | 2 662 506 | ~8.8k+ | — | non copié |
| `logs/obs_followups.json` | 336 756 | file pending | — | non |
| `logs/demo_state.json` closed | — | **30** closed / 1 open | — | 29→30 closed snapshot |
| Combo post-`wired_at` | meta | **n=9** | — | meta copiée |

Events obs (plein) : detect **7467** · refuse **4125** · followup **13462** · buy **138** · close **124**.

Midhold impact field present : **19 100 / 19 858** (~96.2 % **coverage**, mean impact ≠ 96 %).

---

## 2. Pourquoi `paper_p` est absent du snapshot V2.3

| Fait | Preuve |
|------|--------|
| `paper_p` / `p` **jamais** sur `obs_events` | scan plein : `paper_p_any_on_events = 0` |
| `p` vit dans `demo_edge` des **closed/positions** | 30/30 closed ont `demo_edge.p` + `feat_snapshot` |
| Buys jsonl n’embarquent pas `p` | 0/138 buys avec `p` |

**Conclusion** : ce n’est pas une perte au sampling — la variable **n’est pas loggée** sur detect/refuse/buy events.  
Pour V2.4 : joindre `p` uniquement depuis `closed.demo_edge` / state positions (as_of open), jamais reconstruire un `p` historique inventé pour les refusés.

---

## 3. Pourquoi `m1_volume_usd` est absent

| Fait | Preuve |
|------|--------|
| Clé présente sur detect/refuse | schema keys incluent `m1_volume_usd` |
| Valeur **toujours null** | `detect_with_m1 = 0 / 7467` ; `m1_any = 0` |

**Conclusion** : champ réservé / non peuplé runtime — **missing explicite**, pas une feature exploitable. Ne pas imputer.

---

## 4. Pourquoi `n_with_theoretical = 0` sur V2.3

Causes cumulées (snapshot) :

1. Sampling **indépendant** par type (80 premiers) → overlap refuse∩follow mints limité.
2. Followups du sample souvent `status=unavailable` / `reason=http_429` → `price_change_pct_from_detect = null` (raison dominante `no_chg`).
3. Followups d’un **detect antérieur** du même mint : `base_ts < refuse_ts` → join V2.3 skip (`base_before_refuse`).
4. Sur plein corpus, refuse→followup avec chg : **~70/300** (≈23 %) joinables ; ~5m encore plus rare (~16/300).

**Conclusion** : absence de theoretical ≠ absence de followups globaux (7152/13462 ont un chg). Le snapshot + 429 + règles anti-leak ont empêché l’association. Ne **fabrique** pas de label manquant.

---

## 5. Doublons / opportunités indépendantes / ères

| Concept | Mesure / règle |
|---------|----------------|
| Dedup event | `(mint, ts, event)` — V2.3 DQ |
| Même mint ≠ même opportunité | refuse/buy séparés par `detect_ts` + era (MEM-01) |
| Midhold rows | **19 858 ≠ 19 858 i.i.d.** — grouper par mint (67) |
| Ères | fresh 21 nov · post Y67–Y72 · restore p_hi 0.39 · fresh v3 · combo `wired_at` |
| Config shifts | followups OFF combo · page1 force · trail/TP stack · dual encore ON |

Y1–Y81 fenêtres = **réutilisées** → développement only, **pas** holdout indépendant.

---

## 6. Protocole de copie RO (après GO distinct — pas cette mission)

1. ISO-01 probe avant/après.
2. Copier vers `artemis-v2-lab/fixtures/data/full_<date>/` uniquement (jamais write `bot-pc`).
3. Manifeste SHA256 fichier par fichier + `PIN.json` lineage.
4. Exclure `.env`, keys, RPC URLs.
5. Stratify sample si volume trop gros : par ère + event type + mint hash.
6. Vérifier `samefile` faux vs originaux.
7. **Ne pas** déclarer ISO-02 résolu.

**GO copie exécuté 2026-11-25** → `fixtures/data/full_20261125/` + `MANIFEST.json` (SHA256 src≡dest).  
Manquant non bloquant : `paper_scorer_meta.json` (absent live). ISO-02 toujours non résolu.

---

## 7. Labels financiers exploitables (aujourd’hui)

| Label | n | Qualité |
|-------|---|---------|
| `confirmed_pnl` closed | 30 (out+cost) | haute |
| Combo prospectif sol_m | 9 | underpowered |
| Midhold unsellable/dust proxies | rows 19k / mints 67 | dépendance hold |
| Followup theoretical | 7152 chg global | counterfactual ; 429 bias |
| paper_p @ open | 30 closed | acceptés only |

---

## 8. Blocage pour entraînement

Sans copie corpus GO + sealed holdout + embargo hours signés : **aucun modèle V2.4 ne doit être entraîné**.  
Le snapshot 400 events sert aux tests d’infra, pas à un edge claim.
