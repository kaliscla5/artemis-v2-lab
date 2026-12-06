# DATA SOURCE INVENTORY — V2.3 (conception)

Inventaire **prouvé** par fichiers / code / KT.  
Légende disponibilité décision : **Avant** = avant open · **Pendant** = hold · **Après** = post-close / label.  
Coût : **0** = déjà collecté · **RPM** = consomme budget SCAN/MARK · **$** = API payante / abonnement (interdit cette mission).

Mesures manquantes : échantillon `obs_events` n=25 000 (24–25 nov) ; midhold n=18 000 ; scorer artifact ; `ai_x_signal_latest.json`.

---

## 1. Fichiers sources (preuves taille)

| Path | Bytes (session) | Nature |
|------|-----------------|--------|
| `bot-pc/logs/obs_events.jsonl` | ~24.7 MB | detect / followup / refuse / buy / close |
| `bot-pc/logs/obs_followups.json` | ~337 KB | file pending |
| `bot-pc/logs/score_observations.jsonl` | ~2.6 MB | scores obs |
| `bot-pc/logs/jupiter_midhold_marks.jsonl` | ~8.5 MB | marks hold |
| `bot-pc/logs/demo_state.json` | ~44 KB | positions / closed / refuse_counts |
| `bot-pc/logs/ai_paper_scorer_latest.json` | ~3 KB | logistic n_train **310** |
| `bot-pc/logs/ai_pro_antipump_latest.json` | ~248 B | filtre mature |
| `bot-pc/logs/ai_yield_combo_v1_meta.json` | ~2.7 KB | sample combo n=9 |
| `bot-pc/logs/ai_yield_goal_experiment_registry.md` | ~54 KB | Y1–Y81 |
| `bot-pc/logs/obs_quality_latest.md` | ~2 KB | exacts / lags |
| `bot-pc/logs/ai_label_yield_latest.md` | ~0.6 KB | exacts lifetime |
| `bot-pc/logs/ai_x_signal_latest.json` | ~2.6 KB | X — Bearer **absent** |
| `bot-pc/logs/ai_grok_supervisor_latest.json` | ~6.4 KB | Grok shadow |
| LAB `fixtures/combo/fills.jsonl` | (copie) | fills sans secrets |

**Non vérifié / non runtime dominant** : PostgreSQL README, DEX Screener comme source principale, Solana paper bot.

---

## 2. Variables — marché / Gecko (scan + obs)

| Nom | Source | Format | Fréquence | Horodatage | Hist. | Missing* | Fraîcheur | Coût | Fiabilité | Usage actuel | Utilité | Avant/Après | Leak risk |
|-----|--------|--------|-----------|------------|-------|----------|-----------|------|-----------|--------------|---------|-------------|-----------|
| `liquidity_usd` | Gecko pool | float | scan / followup | `ts` event | oui jsonl | 0.27 | cycle ~1–5s scan | RPM SCAN | bonne si HTTP 200 | gates liq / LAR | régime + ranking | Avant (+Après label) | Faible si as_of |
| `price_usd` | Gecko | float | idem | `ts` | oui | 0.27 | idem | RPM | moyenne (≠ Jupiter) | labels / listed | contexte | Avant/Après | Moyen si listed=exec |
| `age_seconds` | Gecko | float | detect | `ts`/`detect_ts` | oui | 0.554 | t0 | 0 | bonne | entry_gate | régime âge | Avant | Faible |
| `m5_buys` / `m5_sells` | Gecko m5 | int | detect | `ts` | oui | 0.27 | fenêtre m5 | 0 | bonne | antipump / combo | momentum | Avant | Faible |
| `m5_volume_usd` | Gecko | float | detect | `ts` | oui | 0.27 | m5 | 0 | bonne | scorer | momentum | Avant | Faible |
| `m5_change_pct` | Gecko | float | detect | `ts` | oui | ~0.27† | m5 | 0 | bonne | antipump / scorer | momentum | Avant | Faible |
| `m1_volume_usd` | Gecko | float | detect | `ts` | oui | partiel | m1 | 0 | moyenne | scorer | micro-mom | Avant | Faible |
| `buy_sell_ratio` | dérivé | float | detect | `ts` | oui | via m5 | — | 0 | bonne | scorer / Y78 | déséquilibre | Avant | Faible |
| `LAR` = liq/age_min | dérivé | float | detect | `ts` | oui | si age/liq | t0 | 0 | bonne | combo floor/cap | sélection | Avant | Faible |
| `pair` / `mint` / `symbol` | Gecko | str | event | `ts` | oui | rare | — | 0 | bonne | join | mémoire | Avant | Faible |
| followup `price_change_pct_from_detect` | Gecko | float | 1/5/15/30m | `base_ts`+offset | oui | dépend exact | label window | RPM OBS | bonne si on_time | labels ML | cible paper | **Après** | **Élevé** si join pré-buy |
| followup `liquidity_change_pct_from_detect` | Gecko | float | idem | idem | oui | idem | idem | RPM OBS | bonne | path / rugs | liq decay | Après | Élevé si leak |

\*taux missing sur 25k events mélangés (detect+followup+refuse…) — pas conditionné au seul detect.  
†`m5_change_pct` présent dans top keys ; missing non recalculé séparément cette session.

**Événements obs (25k)** : followup 13286 · detect 7398 · refuse 4057 · buy 137 · close 122.

**Qualité labels** (`obs_quality` 24 nov 19:40) : exact 5m ~100 % (15–30m fenêtres) ; 15m/30m exacts ↓ (30–53 %) ; HTTP 429 présents fenêtre 60m.

---

## 3. Variables — Jupiter / exécution

| Nom | Source | Format | Fréquence | Horodatage | Hist. | Missing | Fraîcheur | Coût | Fiabilité | Usage | Utilité | Avant/Après | Leak |
|-----|--------|--------|-----------|------------|-------|---------|-----------|------|-----------|-------|---------|-------------|------|
| `sol_multiple` | Jupiter quote/fill | float | mark / close | `ts` midhold / `closed_at` | midhold ~18k ; closed state | midhold sol_m 17917/18000 | V2.2 STALE 30s hyp. | RPM MARK | **haute** pour PnL | exits / KPI | cible exec | Pendant/Après | — |
| `sellable_frac` | Jupiter | float | midhold | `ts` | oui | faible | mark | MARK | haute | midhold exit | exit liq | Pendant | — |
| `marks.*.impact` / priceImpact | Jupiter | float | midhold | `ts` | impact_any 17242/18000 | ~4 % | mark | MARK | moyenne | log Y72 | impact | Pendant | — |
| `out_lamports` / `cost_lamports` | fill paper | int | close | `closed_at` | closed n=29 state | si dust | fill | 0 | haute | V2.1 confirmed_pnl | PnL réel | Après | — |
| `peak_multiple` | state | float | hold | updates | oui | — | live | 0 | haute | trail | trail features | Pendant | — |
| quote HTTP status | Jupiter | int | mark | attempt | V2.2 autopsy | — | attempt | MARK | haute | resilience | quality | Pendant | — |

**Interdit comme KPI** : `listed_multiple` (E23 / Y69).

---

## 4. Variables — décision / refus / sizing

| Nom | Source | Format | Hist. | Missing | Coût | Usage | Avant/Après | Note |
|-----|--------|--------|-------|---------|------|-------|-------------|------|
| `refuse_counts.*` | `demo_state` | counters | session | — | 0 | ops | Avant (agrégat) | keys : antipump, sells_cap, p_min_skip, liq_*, wash_vol, … |
| `refuse_reason` | obs refuse | str | oui | 0.838 global | 0 | mémoire | Avant | dense sur events refuse |
| `score` / `score_breakdown` | scoring obs | float/dict | score_obs 8860 | 0.554 global | 0 | obs | Avant | `holder_share` feature scorer souvent missing flag |
| `p` paper logistic | `ai_paper_scorer_latest` | float | n_train 310 | si feats KO | 0 | dual stake | Avant | **sizing only** — pas Phase 9 |
| `feat_snapshot` | `demo_edge` meta open | dict compact | sur opens | — | 0 | Y75 align | Avant | liq/age/m5/buys/sells/vol/bsr/sb_* |
| `size_usd` | dual 10/22 | float | closed | — | 0 | sizing | Avant | ne pas retune V2.3 |
| `reason` exit | closed | str | oui | — | 0 | autopsy | Après | stop/repli/profit/midhold_* |

---

## 5. On-chain / wallet

| Nom | Preuve existence | Accessibilité | Coût | Fiabilité prédictive | Statut |
|-----|------------------|---------------|------|----------------------|--------|
| `holder_share` | champ scorer + obs | **missing rate 1.0** sur 25k | RPM / RPC | **non prouvée** | présent schema, quasi absent data |
| mint authority / renounced | Y81 probe | code expérimental | RPC | Y81 A no-op | **REJECTED** |
| holders60 / top1 | Y81 | probe | RPC | FP AIR/Club | **REJECTED** |
| dev wallet history | — | **NON PROUVÉ** runtime | ? | — | ne pas inventer |
| coordinated tx graph | — | **ABSENT** preuves | $/? | — | hors inventaire |

---

## 6. Social / Grok / X

| Nom | Source | Preuve | Coût | Latence | Disponibilité | Usage | Statut |
|-----|--------|--------|------|---------|---------------|-------|--------|
| X mentions / engagement | `x_signal.py` → Twitter recent search | `configured=False`, Bearer absent | $ Bearer / quotas | HTTP ~12s | **features missing** | shadow only | non trading |
| Grok priority scores | `grok_supervisor.py` | artefact `ai_grok_supervisor_latest.json` | $ xAI | batch | shadow offline/API | priorisation shadow | **ne jamais brancher buys** |
| LLM foundation corpus | `logs/llm_foundation/` | SUPERVISOR_BRIEF exists | 0 | offline | offline | superviseur | OK offline |

Social = **hypothèses à tester**, pas preuves de rentabilité.

---

## 7. Expérimentations / ères

| Artefact | Contenu | Utilité V2.3 |
|----------|---------|--------------|
| `ai_yield_goal_experiment_registry.md` | Y1–Y81 verdicts | anti-amnésie ; fenêtres saturées |
| combo `wired_at` / era_id | sample prospectif | séparation ères |
| `audit/era.py` + V2.1 provenance | stamps | feature store versioning |
| CF reports entry P1/P3 | simulé | **pas** holdout |

---

## 8. Pump.fun

Pas d’API Pump.fun dédiée prouvée. Découverte = **Gecko** pools Pump.fun (`base_real`). Traiter « Pump.fun » comme label de pool Gecko, pas une source distincte.

---

## 9. Synthèse couverture

| Famille | Couverture data | Prêt V2.3 offline |
|---------|-----------------|-------------------|
| Marché / momentum t0 | forte | oui |
| Labels path | moyenne (followups OFF combo) | partielle |
| Liquidité exit Jupiter | forte midhold | oui |
| PnL exécutable | closed + out/cost | oui (petit n live) |
| On-chain | schema faible / data absente | non |
| Social | artefacts ; Bearer absent | non (sauf offline Grok pack) |
