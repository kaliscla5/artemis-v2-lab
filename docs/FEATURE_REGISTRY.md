# FEATURE REGISTRY — V2.3 (conception)

Registre structuré des variables **existantes** et **proposées**.  
Aucune feature n’est activée en trading. Aucun retune de seuils.

**Conventions**

- `as_of` = dernier timestamp autorisé pour une décision à `t_decision`
- `leak=high` → interdit en features d’entrée
- `family` = market | liquidity | momentum | execution | social | onchain | meta | target
- Statuts : `wired` · `logged` · `derived` · `proposed` · `rejected_exp` · `missing_data`

Scorer colonnes (preuve) : `ai_paper_scorer_latest.json` → `feature_columns` (32) · `n_train=310` · `phase9` off.

---

## 1. Features existantes (entrée / sizing) — wired ou logged

| id | nom | family | source | as_of | leak | statut | notes |
|----|-----|--------|--------|-------|------|--------|-------|
| F001 | age_seconds | market | Gecko detect | detect_ts | low | wired | entry_gate |
| F002 | liquidity_usd | liquidity | Gecko | detect_ts | low | wired | min liq 3000 |
| F003 | price_usd | market | Gecko | detect_ts | med | wired | ≠ exec |
| F004 | m5_volume_usd | momentum | Gecko | detect_ts | low | wired | scorer |
| F005 | m5_buys | momentum | Gecko | detect_ts | low | wired | combo buys≤85 |
| F006 | m5_sells | momentum | Gecko | detect_ts | low | wired | antipump / sells≤28 |
| F007 | buy_sell_ratio | momentum | dérivé | detect_ts | low | wired | scorer |
| F008 | m5_change_pct | momentum | Gecko | detect_ts | low | wired | antipump |
| F009 | score | meta | obs scoring | detect_ts | low | wired | scorer |
| F010 | m1_volume_usd | momentum | Gecko | detect_ts | low | wired | + m1_missing |
| F011 | holder_share | onchain | Gecko/field | detect_ts | low | missing_data | missing≈1.0 |
| F012 | holder_missing | meta | flag | detect_ts | low | wired | impute scorer |
| F013 | resale_ok | liquidity | probe | detect_ts | low | wired | + resale_missing |
| F014 | log_liquidity | liquidity | dérivé | detect_ts | low | wired | |
| F015 | log_m5_volume | momentum | dérivé | detect_ts | low | wired | |
| F016 | log_price | market | dérivé | detect_ts | low | wired | |
| F017 | vol_over_liq | momentum | dérivé | detect_ts | low | wired | |
| F018 | sell_share | momentum | dérivé | detect_ts | low | wired | Y48 parked |
| F019 | trade_count | momentum | dérivé buys+sells | detect_ts | low | wired | |
| F020 | abs_m5_change | momentum | dérivé | detect_ts | low | wired | |
| F021 | buys_per_age | momentum | dérivé | detect_ts | low | wired | |
| F022 | liq_age_ratio | liquidity | LAR | detect_ts | low | wired | floor 4k / cap 25k |
| F023–F031 | sb_* breakdown | meta | score_breakdown | detect_ts | low | wired | sb_holders souvent vide |
| F032 | p_logistic_5m | meta | paper_scorer | detect_ts | low | wired | **sizing only** |
| F033 | feat_snapshot.* | meta | demo_edge open | open_ts | low | logged | Y75 — audit align |
| F034 | antipump_flag | momentum | rule m5≥10 & sells&lt;20 | detect_ts | low | wired | mature ; Y66 local opt |
| F035 | refuse_reason | meta | demo_paper_allows | detect_ts | low | logged | mémoire |

---

## 2. Features exécution / hold (V2.1–V2.2)

| id | nom | family | source | as_of | leak | statut | notes |
|----|-----|--------|--------|-------|------|--------|-------|
| F100 | sol_m_mark | execution | Jupiter | mark_ts | — | logged | midhold |
| F101 | sellable_frac | liquidity | Jupiter | mark_ts | — | logged | exit dust |
| F102 | impact_pct | liquidity | Jupiter | mark_ts | — | logged | ~96 % midhold |
| F103 | quote_status | execution | V2.1 classify | mark_ts | — | proposed→V2.2 | ok/partial/stale/unpriced/unsellable |
| F104 | quote_age_s | execution | V2.2 | now-mark_ts | — | proposed | STALE_SEC=30 hyp. |
| F105 | temp_fail_streak | execution | V2.2 | mark | — | proposed | blind_near_stop |
| F106 | mark_urgency | meta | V2.2 priority | mark | — | proposed | **pas** filtre entrée |
| F107 | confirmed_pnl | target | V2.1 | fill | — | wired lab | out/cost only |
| F108 | liq_cons_usd | liquidity | V2.1 books | mark | — | wired lab | pas d’échelle Y69 |

---

## 3. Features / labels après décision (cibles — leak=high en entrée)

| id | nom | family | horizon | leak | statut | usage légitime |
|----|-----|--------|---------|------|--------|----------------|
| T001 | label_ret_1m/5m/15m/30m | target | followup | **high** | logged | train paper **après** split as_of |
| T002 | path_mark_120/180 | target | path | high | logged partiel | exits paper — optimism E10 |
| T003 | sol_multiple_exec | target | close | — | logged | KPI live |
| T004 | exit_reason | meta | close | — | logged | autopsy |
| T005 | would_have_sol_m_if_taken | target | CF | high | proposed | Opportunity Memory — **counterfactual** label |

---

## 4. Features proposées V2.3 (pas encore codées)

| id | nom | family | besoin data | faisabilité | priorité | risque |
|----|-----|--------|-------------|-------------|----------|--------|
| P001 | regime_detect_rate_1h | market | obs detect counts | haute offline | P1 | surfit horaire (Y10 REJECTED) |
| P002 | regime_refuse_mix | market | refuse_counts window | haute | P1 | biais sélection |
| P003 | regime_dust_rate_rolling | liquidity | closed sol_m≈0 | moyenne (petit n) | P2 | underpowered |
| P004 | liq_velocity | liquidity | Δliq followups | moyenne OBS ON | P1 | leak si mal as_of |
| P005 | exit_gap_listed_vs_sol | liquidity | listed vs sol | haute | P1 | pédagogie Y69 |
| P006 | time_to_first_good_mark | execution | V2.2 autopsy | haute | P1 | ops qualité |
| P007 | social_mention_velocity | social | X Bearer | **bloqué** | P3 | coût + bots |
| P008 | grok_priority_shadow | social | pack offline | moyenne | P3 | ne pas wire |
| P009 | creator_rug_prior | onchain | historique créateurs | **ABSENT** | P3 | inventer interdit |
| P010 | top1_holder_share | onchain | RPC | Y81 REJECTED | P3 | FP |
| P011 | mom_accel_buys | momentum | m1 vs m5 | haute | P2 | déjà saturé entrée |
| P012 | mom_decel_flag | momentum | path Après | high leak entrée | P2 | smart exit V2.4 |

---

## 5. Règles d’enregistrement (futur FS-01)

1. Toute feature a un `id`, `version`, `era_id` optionnel, `producer`.
2. Split train/val/test **temporel** (pas random sur mints contemporains).
3. Jointure uniquement `feature.as_of ≤ decision_ts`.
4. Missing explicite (`*_missing`) — jamais silent 0 pour holder/resale.
5. Dédup clé `(mint, decision_ts, feature_set_version)`.
6. Raw vs derived : raw immuable ; derived recalculable.

---

## 6. Compatibilité modules

| Module | Consomme | Produit |
|--------|----------|---------|
| `demo_edge` | F001–F035 | feat_snapshot, refuse |
| `paper_scorer` | F001–F031 | F032 |
| `real_exec` / midhold | F100–F102 | marks jsonl |
| `artemis_fin` | F103, F107–F108 | books / kill shadow |
| `artemis_exec` | F103–F106 | autopsy / priority |
| Opportunity Memory (proposé) | F* + T* | rows mémoire |
