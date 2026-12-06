---
title: ARTEMIS V2.2 — plan d’implémentation (conception)
status: lab-implemented-2026-11-24
date: 2026-11-24
---

# ARTEMIS V2.2 — EXECUTION INTELLIGENCE

Conception seulement. Aucun module `artemis_exec/` n’a été créé. Aucun test V2.2 n’a été ajouté. `bot-pc/` non modifié. Phase 9 interdite. `REAL_ORDERS=no`.

Autres livrables : `EXECUTION_ARCHITECTURE.md` · `EXECUTION_TEST_PLAN.md` · `EXECUTION_BENCHMARK_PROTOCOL.md`.

---

## 1. Règles de ce lot (après GO)

- Travailler uniquement sous `E:\artémis\artemis-v2-lab\`.
- Réutiliser V1 (`should_exit_multiple`, `quote_is_missing_route`, mid-hold, pre-scan exits) et V2.1 (`classify_quote`, `confirmed_pnl_usd`, `kill_view` `shadow_only`).
- Ne pas changer filtres combo, sizing, seuils kill 120/120/6, TP 2.0, SL 0.65, trail 1.30/0.22/hot 0.12.
- Ne pas brancher sur BASELINE ni relancer le PID PAPER.
- Fixtures et horloge simulée uniquement. Zéro appel réseau. Zéro API payante.
- Tous les tests V2.1 restent verts.

---

## 2. Validation V2.1 (rejouée avant conception)

Preuve : `reports/v2_1_recheck.txt` (cette session).

| Contrôle | Résultat | Preuve |
|----------|----------|--------|
| Tests fonctionnels | **28/28 OK** | `Ran 28 tests in 0.588s` / `OK` |
| Dont isolation | **9/9 OK** (`test_01`…`test_09`) | même fichier |
| SHA seed = PIN | **PASS** 12 modules | script provenance |
| SHA disque bot-pc = PIN | **PASS** (octets exécutés inchangés) | idem |
| seed `samefile` bot-pc | **PASS** (copies, pas liens) | idem |
| BASELINE | `a66e94a747be104f99bc57a45899a3af2511ad5e92b7f0f469b5e1fd86ff33d1` inchangé | fichier gel + copie freeze |
| Copie freeze ≠ inode BASELINE | **PASS** | `os.path.samefile` faux |
| `state_min.json` ≠ `demo_state.json` | **PASS** | idem |
| `.env` dans le LAB | **absent** | rglob |
| `kill_view.shadow_only` | **True** câblé | `kill_shadow.py` L222 |
| Import `real_exec` / `execute_order` dans `artemis_fin` | **aucun** | grep (les mentions sont des commentaires d’origine) |
| Verrou PAPER | PID **9396** vivant | `logs/demo_singleton.pid` lu, pas tué |

### Isolation réelle (au-delà des dossiers)

Ce qui est **prouvé** :

- `guarded_write` lève `LabWriteForbidden` **avant** `open()` vers `bot-pc` (test_04).
- Les copies seed et freeze n’ont pas le même inode que les originaux.
- Le package `artemis_fin` n’importe pas le moteur, n’appelle pas `execute_order` / `paper_fill` / `swap_tx` / `save_state`.
- `tripped_cons` est marqué `shadow_only=True` et n’est lu par aucun lanceur.

Ce qui **n’est pas** une isolation OS :

- L’utilisateur Windows propriétaire du vault peut écrire dans `bot-pc` depuis n’importe quel Python s’il contourne `guarded_write`.
- Pas d’ACL deny. Le venv utilisé pour lancer les tests est `bot-pc\.venv` (interpréteur seulement).
- Un futur module qui ferait `Path(r'E:\artémis\bot-pc\...').write_text` ne serait pas arrêté par le système de fichiers.

**Pas un défaut critique d’arrêt** : aucune mutation BASELINE, aucun ordre, tests verts. C’est une **limite** à durcir au GO V2.2 (ticket ISO-01 : pare-feu I/O dans les tests, `builtins.open` intercepté). Sans ISO-01, la séparation de dossiers seule resterait insuffisante — d’où le ticket, pas un GO d’implémentation globale.

`shadow_only` ne peut pas déclencher d’ordre : `KillView` est une dataclass retournée ; aucun appel à `execute_order`, `DemoBook.paper_fill`, `JupiterRpc.swap_tx` ou `save_state`. Les tests ne patchent pas un client réseau réel.

---

## 3. Inventaire — déjà là vs à améliorer

Voir `EXECUTION_ARCHITECTURE.md` §2 pour le détail fonction par fonction.

| Zone | Déjà présent (ne pas dupliquer) | Trou réel V2.2 |
|------|----------------------------------|----------------|
| Décision SL/TP/trail | `should_exit_multiple` : stop → trail → TP | **figé** — hors lot |
| Mid-hold dust/unsellable | `_midhold_emergency_reason`, flags EXIT | 429 rend le snapshot inutilisable ; repli sur snap **périmé** |
| Quote Jupiter | `JupiterRpc.quote`, timeout 20 s | **aucun** retry/backoff Jupiter ; `except Exception: return None` |
| Route partielle | `sellable_amount` (halve si route morte) + échelle Y69 | échelle interdite dans l’équité V2.1 ; V1 s’en sert encore pour le stop |
| 429 Gecko | `obs_collect._note_http_429`, CD max 45 s, page1 | Jupiter **hors** ce limiteur |
| 429 Jupiter | `quote_is_missing_route` = faux | traité comme cotation illisible, pas comme erreur temporaire classée |
| Pre-scan exits | `run_demo` sorties **avant** `fetch_pairs` | budget quotes non partagé ; turbo = `run_real_cycle` complet |
| Sleep ouvert/hot | 5 s vide / 1 s open / 1 s hot | pas de file d’attente par urgence |
| Kill | live au coût ; V2.1 shadow MTM | déjà fait — ne pas retoucher les seuils |
| Tracker / era | V2.1 forward-only | hors lot exécution |
| Ordres | `execute_order` démo = `paper_fill` | **ne pas appeler** dans V2.2 |

---

## 4. Conception (à implémenter seulement après GO)

Nouveau paquet **lab** `artemis_exec/` (n’existe pas encore) :

| Module | Rôle |
|--------|------|
| `firewall.py` | Interdit `open`/`write` sous `bot-pc` pendant les tests |
| `errors.py` | Classe d’erreur : `temporary` / `missing_route` / `stale` / `incoherent` — copie de `quote_is_missing_route` |
| `resilience.py` | Retry borné + backoff **sur horloge simulée** ; jamais `confirmed_pnl` sur temporaire |
| `budget.py` | Jetons `MARK` vs `SCAN` vs `OBS` par cycle simulé |
| `priority.py` | Ordonnancement des **marques**, pas des règles de vente |
| `autopsy.py` | Journal d’événements (faits vs contre-factuel étiqueté) |
| `replay.py` | Moteur A = V1 ; moteur B = V2.2 ; même `should_exit_multiple` |

Couche V2.1 inchangée : `classify_quote`, livres, `kill_view`.

---

## 5. Tickets (prêts à coder après GO, sans nouvel audit général)

### ISO-01 — Pare-feu I/O
- Patch `builtins.open` + `Path.write_text` dans `tests` setUp.
- Toute écriture dont le resolve est sous `bot-pc` → `LabWriteForbidden`.
- Acceptation : test qui tente d’écrire `demo_state.json` sans passer par `guarded_write` et échoue. SHA BASELINE inchangé.

### RES-01 — Classificateur + retry borné
- Entrée : exception ou HTTP status + âge du mark.
- Sortie : `QuoteAttempt{status, retry_in_ticks, give_up}`.
- Bornes **lab** (pas live) : 429/500/503 → max **2** retries, backoff 1 puis 2 ticks ; timeout → **1** retry ; 400 route → 0 retry, `unsellable` ; incohérent (`outAmount` absent) → `unpriced`, 0 retry.
- Interdit : écrire `sol_multiple=0` ou `confirmed_pnl` sur temporaire.
- Interdit : garder un mark `ok` plus vieux que `STALE_SEC=30` comme frais.
- Danger non masqué : `unpriced` consécutifs ≥ 3 **et** dernier `sol_m` connu ≤ 0.80 → drapeau `blind_near_stop` (priorité, pas vente nouvelle).

### PRI-01 — Priorité de surveillance
- Score d’urgence (architecture §4). Trie la liste des positions **avant** de dépenser le budget MARK.
- N’appelle **pas** `should_exit_multiple` avec d’autres seuils.
- Si le budget est épuisé : positions restantes = `unpriced` ce tick, pas une perte.

### BUD-01 — Budget de flux
- Par tick simulé : `MARK_QUOTES` + `SCAN_GETS` + `OBS_GETS` plafonnés.
- Défaut proposé (lab) : MARK 8, SCAN 1, OBS 0 (followups déjà off en live).
- Une saturation SCAN n’empêche pas MARK (reproduit l’intention pre-scan V1, de façon testable).
- Interdit d’émettre un GET réel.

### AUT-01 — Autopsie
- Un événement par tentative de quote / décision / skip budget.
- Champs §7 de la mission. `theoretical_px` étiqueté `counterfactual`, jamais `executable`.

### SIM-01 — Replay A vs B
- Même bande d’événements. A = ordre FIFO V1 + swallow Exception. B = RES+PRI+BUD.
- Métriques : protocole benchmark. **Pas** une preuve de rentabilité prospective.

### TEST-01 — Suite §9 + régression V2.1
- Voir `EXECUTION_TEST_PLAN.md`.
- Commande : `python -m unittest tests.test_fin_books tests.test_lab_isolation tests.test_exec_v22`.
- Aucun résultat annoncé sans fichier `reports/`.

Hors tickets : `should_exit_multiple`, `lancer_demo_exec.py`, `DEMO_*` live, gates, APPROVALS, Phase 9.

---

## 6. Fichiers concernés

**Lecture seule (seed LAB, copies des octets exécutés)**  
`seed/real_exec.py` · `seed/main.py` · `seed/obs_collect.py` · `seed/sim_rules.py` · `seed/windows/lancer_demo_exec.py`

**Réemploi V2.1 (ne pas casser)**  
`artemis_fin/books.py` · `kill_shadow.py` · `guard.py` · `provenance.py` · `tracker_forward.py` · `tests/test_fin_books.py` · `tests/test_lab_isolation.py`

**Création après GO**  
`artemis_exec/*.py` · `tests/test_exec_v22.py` · `fixtures/exec/*.json` · `reports/v22_*.txt`

**Interdits**  
tout sous `E:\artémis\bot-pc\` · `.env` · `demo_state.json` live · BASELINE · gates

---

## 7. Risques et limites

- Le replay ne prouve pas le live : pas de jitter réel Jupiter, pas de 429 corrélé Gecko+Jupiter mesuré.
- Un retry trop généreux en live (hors scope) augmenterait le RPM et aggraverait le 429. Les bornes lab sont **plus serrées** que « retry infini ».
- Prioriser les positions près du SL peut retarder un TP sur un autre bag si budget MARK=8 et 10 ouverts — c’est voulu, à mesurer (métrique `starved_marks`).
- L’échelle partielle Y69 reste dans V1 ; B utilise le livre V2.1 (morceau seulement) pour la **décision de risque simulée**, tout en appliquant **les mêmes** seuils `should_exit_multiple` sur le multiple que V1 aurait vu **si** on teste l’équivalence de règle. Le protocole distingue « multiple V1 (scalé) » et « multiple conservateur (non scalé) » — deux colonnes, une seule règle de vente figée sur le multiple V1 pour l’équivalence stratégique.
- `STALE_SEC=30` reste une hypothèse lab (GO V2.1 point 3 non relancé).

---

## 8. Rollback

Supprimer `artemis_exec/` et `tests/test_exec_v22.py` si créés. Le LAB V2.1 et `bot-pc` restent. Pas de commit `bot-pc`.

---

## 9. Validation humaine requise avant code

1. GO d’implémentation V2.2 dans le LAB.
2. Bornes retry (2 / 1) et budget MARK=8.
3. Confirmer que le score d’urgence ne devient **pas** un nouveau filtre d’entrée.
4. Confirmer `STALE_SEC=30` pour les marks d’exécution (hypothèse).
5. Pas de branchement live.

Sans le point 1 : arrêt. (Cet arrêt est l’état actuel.)
