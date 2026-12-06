---
title: ARTEMIS V2.3 — Data Intelligence Foundation
status: lab-implemented-2026-11-25
date: 2026-11-25
---

# ARTEMIS V2.3 — DATA INTELLIGENCE FOUNDATION

**LAB implanté** (`artemis_data/`). Aucun entraînement. Aucun branchement live.  
`REAL_ORDERS=no` · Phase 9 interdite · BASELINE / PAPER intouchables.  
Preuve : `reports/v23_post.txt` · tests **81/81** (58 régression + 23 V2.3).

Livrables compagnons :

- `DATA_SOURCE_INVENTORY.md`
- `FEATURE_REGISTRY.md`
- `DATA_QUALITY_ARCHITECTURE.md`
- `OPPORTUNITY_MEMORY_DESIGN.md`
- `V2_4_PREDICTIVE_READINESS.md`

---

## 1. Validation des acquis (rejouée avant conception)

| Contrôle | Résultat | Preuve |
|----------|----------|--------|
| Tests V2.1 + V2.2 | **58/58 OK** (28 + 30) | `python -m unittest …` cette session |
| ISO-01 probe | canary / BASELINE / demo_state bloqués | `reports/iso01_probe.txt` |
| BASELINE SHA | `a66e94a747be104f…` inchangé | lecture fichier gel |
| PAPER | PID **9396** vivant | `demo_singleton.pid` lu, non tué |
| Branchement live | **aucun** | LAB hors `bot-pc` |
| Secrets | non lus | pas de `.env` |

### Composants réutilisables (ne pas reconstruire)

| Couche | Réutiliser |
|--------|-----------|
| V2.1 | `classify_quote`, `confirmed_pnl_usd`, `equity_books`, `kill_view(shadow_only)`, `stamp_trade` / era_id, `guarded_write` |
| V2.2 | `firewall` ISO-01, budgets MARK/SCAN/OBS, priorité, retry borné, autopsy (faits vs contre-factuel), replay A/B |
| V1 (seed/lecture) | `obs_events.jsonl`, midhold marks, `refuse_counts`, `feat_snapshot`, `paper_scorer` features, registry Y*, combo prereg/era |
| KT | `cerveau/artemis-v1-kt/*` — inventaire, erreurs E*, reco §12 |

### ISO-01 — risque ouvert

Le pare-feu Python **n’est pas** une isolation système. Un process du même utilisateur Windows peut écrire dans `bot-pc` hors patch.

**Solution système proposée (sans élévation automatique, sans modification ACL par l’agent)** — conception uniquement :

| Option | Principe | Qui agit | Niveau |
|--------|----------|----------|--------|
| **A — Compte lab dédié** | Utilisateur Windows `artemis-lab` : droits **lecture** sur `bot-pc\logs` (RO) + **écriture** seulement sous `artemis-v2-lab\`. ACL posées **une fois** par Kalis (UAC manuelle). | Humain | Fort |
| **B — Conteneur / sandbox locale** | Docker Desktop ou sandbox process avec bind `bot-pc:ro` et `artemis-v2-lab:rw`. Pas de NTFS ACL vault. | Humain + GO | Fort |
| **C — Worktree / copie data RO** | LAB consomme uniquement des **snapshots** copiés dans `fixtures/` (déjà le pattern). Jamais d’écriture vers paths live. | Agent après GO | Moyen (déjà partiel) |
| **D — Garde continue** | ISO-01 + SHA canary avant/après chaque suite + test « aucun fichier nouveau sous bot-pc ». | Agent | Faible–moyen |

**Recommandation** : conserver D en permanence ; préparer ticket **ISO-02** (option A ou B) pour GO humain séparé — **hors** autorisation V2.3 code, et **hors** privilèges auto.  
Cette mission **ne modifie pas** les permissions Windows.

---

## 2. Objectif V2.3 (après GO code)

Construire une **infrastructure de données** lab : inventaire versionné, mémoire d’opportunités, feature store as_of, qualité/résilience, **sans** changer stratégie / sizing / combo / TP-SL / kill, **sans** API payante, **sans** train opérationnel.

V2.3 = **préparer** V2.4 prédictif. V2.4 = hors scope.

---

## 3. Tickets proposés (à coder seulement après GO)

| ID | Contenu | Priorité | Faisabilité | Coût |
|----|---------|----------|-------------|------|
| **ISO-02** | Pack doc + script *non exécuté* pour compte lab / mount RO (humain) | P1 | Haute | 0 API |
| **INV-01** | Catalogue machine-readable des sources (schéma JSON) depuis inventory | P0 | Haute | 0 |
| **MEM-01** | Opportunity Memory : schéma + writers fixtures (detect/accept/refuse/outcome) | P0 | Haute | 0 |
| **FS-01** | Feature store as_of minimal (parquet/jsonl lab) + anti-leak tests | P0 | Haute | 0 |
| **DQ-01** | Qualité : stale/missing/contradiction/dedup ; budgets V2.2 | P0 | Haute | 0 |
| **REG-01** | Feature registry versionné + labels before/after decision | P0 | Haute | 0 |
| **REGIME-01** | Agrégats marché **offline** depuis histos déjà copiés (pas de filtre live) | P1 | Moyenne | 0 |
| **LIQ-01** | Features liquidité / impact / sellable_frac (réuse midhold + V2.1) | P1 | Haute | 0 |
| **MOM-01** | Features momentum t0 (m5 buys/sells/bsr/vol) — déjà dans scorer | P1 | Haute | 0 |
| **CHAIN-01** | Schema placeholders on-chain (Y81) — **pas** de fetch ; doc coûts | P2 | Basse (données) | ? |
| **SOC-01** | Schema X/Grok shadow — features missing si pas de Bearer ; 0 appel | P2 | Moyenne | 0 si offline |
| **RDY-01** | Checklist readiness V2.4 + seuils n / sealed holdout | P1 | Haute | 0 |

Hors tickets : entraînement, ranking live, smart entry/exit, adaptive sizing, Phase 9, abonnements.

---

## 4. Ce qui est immédiatement réalisable vs bloqué

### Immédiat (données déjà sur disque, 0 API)

- Mémoire opportunités à partir de `obs_events` (detect/refuse/buy/close) + `demo_state.closed` + `refuse_counts`.
- Feature store t0 depuis colonnes `paper_scorer` (`n_train=310`) + `feat_snapshot` (Y75).
- Liquidité/exit features depuis `jupiter_midhold_marks.jsonl` (~18k lignes, impact présent ~96 %).
- Régimes **rétrospectifs** (counts detect/refuse/buy par fenêtre) depuis `obs_events` (~25k+ lignes).
- Tests anti-leak temporels + non-mutation BASELINE.

### Nécessite plus de données / budget / GO séparé

| Besoin | Blocage preuve |
|--------|----------------|
| Social X dense | `X_BEARER_TOKEN` **absent** (`ai_x_signal_latest.json` status) — pas de posts |
| Grok live features | API xAI payante / clé — **interdit** cette mission ; artefacts shadow existants seulement |
| On-chain holders / mint authority | Y81 **REJECTED** ; `holder_share` missing rate **1.0** sur échantillon 25k obs |
| Labels 15m/30m denses pendant combo | `DEMO_OBS_FOLLOWUPS=no` temporaire → exacts 15/30 dégradés (obs_quality) |
| Sealed holdout forward | `prereg/forward_test_001` sealed **false** ; APPROVALS non signés |
| Sample combo prospectif | n=9 ≪ 40–60 (meta 24 nov) — underpowered pour claim |

---

## 5. Priorisation économique (résumé)

Voir détail dans `V2_4_PREDICTIVE_READINESS.md` § priorité. Ordre recommandé :

1. **Opportunity Memory + Feature Store as_of** — débloque tout apprentissage sur refusés ; coût 0 ; impact structurel max.
2. **Data quality + budgets V2.2** — évite corruption et famine MARK.
3. **Liquidity / exit features** — déjà corrélées aux pertes rugs (Y69/Y72) ; n midhold large.
4. **Market regime offline** — contexte ; pas un filtre.
5. **Momentum t0** — déjà dans scorer ; formaliser registry, pas retune.
6. **Social / on-chain** — hypothèses ; coût/latence élevés ; preuves faibles (Y81, X missing).

---

## 6. Critères d’acceptation (après futur GO code)

- V2.1 28 + V2.2 30 restent verts.
- Aucune écriture sous `bot-pc` ; SHA BASELINE inchangé ; PID PAPER intact.
- Aucun `requests` / socket dans les modules data (sauf fixtures).
- Opportunity Memory distingue théorique vs exécutable (réuse règle autopsy).
- Feature store refuse toute jointure future→passé (tests leak).
- Aucun modèle entraîné ; aucun changement DEMO_*.
- ISO-01 reste risque ouvert documenté ; ISO-02 non auto-appliqué.

---

## 7. Rollback

Supprimer `artemis_data/` et tests associés s’ils sont créés après GO. V2.1/V2.2 et `bot-pc` inchangés.

---

## 8. Arrêt

Sans GO humain explicite d’implémentation V2.3 : **aucune écriture de code**.  
Ne pas commencer V2.4.
