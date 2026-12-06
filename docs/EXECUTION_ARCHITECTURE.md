# EXECUTION ARCHITECTURE — V2.2 (conception)

État : non implanté. S’appuie sur les octets seed (exécutés) et sur V2.1.

---

## 1. Couches

```text
[fixtures / horloge simulée]
        |
        v
 firewall.py          -- interdit I/O bot-pc (tests)
        |
        +-- budget.py        jetons SCAN | MARK | OBS
        |
        +-- priority.py      ordre des positions à marquer
        |
        +-- resilience.py    retry/backoff classifié
        |         |
        |         v
        |   V2.1 classify_quote / books
        |
        +-- should_exit_multiple (V1, figé)   <-- seule décision de vente
        |
        +-- autopsy.py       faits vs contre-factuel
        |
        +-- kill_view        shadow_only, seuils inchangés
        |
        X  execute_order / swap_tx / save_state(bot-pc)   INTERDIT
```

Le moteur de trading V1 n’est pas recopié. V2.2 **orchestre les marques** et **classe les erreurs**. La vente simulée appelle `should_exit_multiple` avec les mêmes `hard_stop` / `trail_arm` / `trail_drop` / `take_profit` que le launcher (`0.65`, `1.30`, `0.22`/`0.12`, `2.0`).

---

## 2. Fonctions V1 réutilisables (seed)

### 2.1 Cotations Jupiter

| Fonction | Fichier | Comportement | Améliorer ? |
|----------|---------|--------------|-------------|
| `JupiterRpc.quote` | `seed/real_exec.py` L836 | GET lite-api, timeout 20 s, `raise_for_status` | Wrapper résilience autour, pas un second client HTTP |
| `_quoted_sol_multiple` | L1170 | `except Exception: return None` ; scale partielle | Classer l’exception ; ne pas avaler 429 comme « pas de multiple » sans statut |
| `_jupiter_sell_frac_mark` | L1291 | 0.5 / 1.0 + `impact_pct` | Réutiliser ; 1 frac si budget serré (priorité), pas un nouvel algo |
| `_quote_price_impact_pct` | L1278 | aliases Jupiter | Tel quel |
| `public_quote` | `seed/main.py` L329 | papier sans swap | Hors chemin `run_demo` actuel |

### 2.2 Surveillance / cycle

| Fonction | Comportement | Améliorer ? |
|----------|--------------|-------------|
| `run_demo` L2961–3002 | **Exits before scan** ; turbo si trail armé | Intention bonne ; turbo rappelle `run_real_cycle` entier (quotes mid-hold × N) |
| `_cycle_pause_with_opens` | 5 s / 1 s open / 1 s hot | Garder les durées live ; en simu = ticks, pas `time.sleep` |
| `run_real_cycle` | FIFO `for pos in positions` | Remplacer l’ordre par `priority.sort` **dans le replay B seulement** |
| `_record_mid_hold_jupiter` | jsonl Y72 | En lab : append fixture, pas `bot-pc/logs/...` |

### 2.3 Sorties (règles **figées**)

| Fonction | Ordre | Params live launcher |
|----------|-------|----------------------|
| `should_exit_multiple` | 1 stop ≤ 0.65 · 2 trail si peak ≥ 1.30 et giveback · 3 TP ≥ 2.0 | `DEMO_TRAIL_DROP_HOT=0.12` si peak ≥ 2.0 |
| `sol_exit_base` | quote SOL ; mid-hold urgence si pas déjà SL/TP/trail | Ne pas changer le if |
| `_midhold_emergency_reason` | `sellable_frac` ≤ 0.05 ou `sol_m` ≤ 0.05 | Seuils inchangés |

`should_exit` listed (Gecko) n’est **pas** le chemin `base_real` quand Jupiter répond. Y69 : si SOL illisible, **pas** de repli listed.

### 2.4 Invendable / HTTP / retries existants

| Fonction | 429 / timeout | Route morte |
|----------|---------------|-------------|
| `quote_is_missing_route` | **faux** (garde le candidat) | 400 / texte route → vrai |
| `sellable_amount` | **raise** (pas un missing) | `amount //= 2` jusqu’à 0 |
| Boucle vente L2000–8 | raise si pas 0x1788/route/400 | halve size |
| `probe_resale` | 429 n’est pas no_sell_route | < 1/4 → no_sell_route |
| Gecko `fetch_pairs` | backoff + `_note_http_429` | — |
| `obs_collect` | RPM adaptatif 5–20, CD 45 s | — |

**Trou** : Jupiter n’a pas d’équivalent de `_note_http_429`. Un 429 dans `_quoted_sol_multiple` devient `None` → pas de stop, sauf urgence mid-hold **si** un ancien snap dit unsellable (risque de snap périmé, L1451 `snap or pos.get("jup_midhold")`).

### 2.5 Liquidité / fraîcheur

- Impact : lu, pas utilisé par `should_exit_multiple`.
- Fraîcheur : **absente** du V1 (pas de `quote_ts` sur le mark live). V2.1 `STALE_SEC=30` existe dans le LAB seulement.
- Dégradation rapide : non détectée (pas de Δliq). Mid-hold `sol_m` dust 0.05 est un proxy tardif.

### 2.6 V2.1 à réutiliser

`classify_quote` · `confirmed_pnl_usd` · `liquidation_usd` · `kill_view` (`shadow_only=True`) · `guarded_write`.

Ne pas recréer un second classificateur 429 vs 400. `errors.py` **importe** la copie V2.1 `quote_is_missing_route`.

---

## 3. Execution Resilience Engine (proposé)

Entrée : `attempt_quote(clock, pos, budget, last_mark) → Mark`.

États (déjà V2.1) : `ok` | `partial` | `unsellable` | `stale` | `unpriced`.

Politique retry (horloge **simulée**, 0 I/O) :

| Classe | Retry | Backoff ticks | Effet livre |
|--------|-------|---------------|-------------|
| 429, 500, 503, timeout, connexion | ≤ 2 (timeout ≤ 1) | 1, 2 | `unpriced`, `confirmed_pnl` inchangé |
| 400 missing route | 0 | — | `unsellable`, liq_cons=0, pas de PnL confirmé tant que non fill |
| payload sans `outAmount` | 0 | — | `unpriced` |
| mark plus vieux que 30 s | 0 (requiert un nouveau tick) | — | `stale`, pic conservateur gelé |

Anti-masque : compteur `temp_fail_streak`. À ≥ 3 et dernier `sol_m` ≤ 0.80 → `blind_near_stop` (PRI le met en tête). Toujours pas une perte confirmée.

Incohérent : `outAmount` présent mais `outputMint` ≠ SOL → `unpriced` (comme V1 `return None`), pas `unsellable`.

---

## 4. Position Priority Engine (proposé)

Ne change **aucune** constante de vente. Sortie = permutation des `position_id`.

```
score =
  100 if status in {unsellable} or sellable_frac ≤ 0.05
+  90 if blind_near_stop
+  80 if last_sol_m is not None and last_sol_m ≤ 0.70   # près SL 0.65
+  70 if peak_multiple ≥ 1.30                           # trail armé
+  60 if last_sol_m ≥ 1.90                              # près TP 2.0
+  50 if quote_age_s > 30 or status in {stale, unpriced}
+  40 if temp_fail_streak ≥ 2
+  size_usd / 10                                        # 2.2 vs 1.0
```

Égalité : `size_usd` desc, puis `opened_at` asc (plus vieux d’abord).

Interdit : skip d’une position « loin des seuils » **pour toujours**. Chaque tick, les non servies restent dans la file ; un compteur `starved_ticks` les remonte (+15 / tick starved, plafonné).

---

## 5. Indépendance des flux (proposé)

V1 aujourd’hui (même PID) :

1. Pre-scan `run_real_cycle(views=[])` si opens.
2. Turbo 1 burst si trail hot (`DEMO_EXIT_TURBO_BURSTS=1`).
3. `fetch_pairs` Gecko (peut 429 / CD 45 s).
4. `run_real_cycle(views)` achats + encore des marks.
5. Sleep 1–5 s.

OBS followups **off**.

V2.2 simu : trois files, un scheduler :

| Flux | Budget/tick | Bloqué par 429 Gecko ? |
|------|-------------|-------------------------|
| MARK (Jupiter fictif) | 8 quotes | **non** |
| SCAN (Gecko fictif) | 1 GET | oui, skip SCAN seulement |
| OBS | 0 | — |

Un GET SCAN en cooldown n’empêche pas MARK. C’est la version testable de « exits before scan ». Interdit de lancer un second processus marché.

---

## 6. Autopsie

Événement append-only (fixture jsonl lab) :

```
ts_sim, position_id, event
  mark_attempt | mark_ok | mark_unpriced | mark_stale | mark_unsellable
  budget_skip | retry_scheduled
  exit_signal   # raison should_exit_multiple ou midhold_*
  fill_sim      # paper_fill **simulé** dans le replay, pas live
```

Champs optionnels si présents : `quote_ts`, `latency_ticks`, `first_executable_ts`, `http_status`, `impact_pct`, `fee_usd`, `slippage_usd` (null si pas de mid), `gap_theoretical_vs_quoted`, `missed_exit_hypothesis`.

`gap_theoretical_vs_quoted` porte `kind=counterfactual`. Un test refuse un rapport qui l’affiche comme `kind=executed`.

---

## 7. Ce qu’on ne construit pas

- Nouveau TP/SL/trail.
- Nouveau client Jupiter HTTP.
- Worker multiprocessing.
- Branchement `run_demo`.
- Grok / Phase 9 / sizing / combo filters.
