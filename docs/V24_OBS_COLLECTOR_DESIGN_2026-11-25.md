# Collecteur d’observation prospectif — conception v2 (2026-11-25)

**Statut** : conception v2. **STOP** avant implémentation.  
LAB only · REAL_ORDERS=no · Phase 9 interdite · aucun réseau dans cette mission.  
Légende **V** / **R** / **H**.

Labels : `collapse_*` seuil **0.05** (`artemis_data/collapse_labels.py`).  
Référence économique : **c\*≈0.36** sur le forward combo n=13 (**H** de contexte, pas une loi, pas un seuil PAPER).

---

## 0. `collapse_at_entry` = 2 trades (**V**)

| Trade | Classe autopsie | Label v2.4 | Règle |
|-------|-----------------|------------|--------|
| **HERMANO** | ALREADY_DUST | `collapse_at_entry` | 1er tick déjà `sol_m≈0.00018` |
| **MEMEPLOYED** | NO_MIDHOLD | `collapse_at_entry` | 0 tick **et** hold **5.1 s ≤ 8 s** |

Les 9 autres collapses du corpus = `collapse_gap`.

---

## 1. Horizons 5 / 15 / 60 min (**remplace 45 min**)

**V** : hold médian des survivants closed ≈ **360 s (~6 min)**.

| Horizon | Rôle |
|---------|------|
| **5 min** | Sous la médiane survivant : collapse précoce (HERMANO ~5 s, FIREFLY ~1 min, beaucoup de GAP < 6 min) |
| **15 min** | Au-dessus de la médiane ~6 min : le token est-il encore vivant après un hold « normal » |
| **60 min** | Queue longue (ADYTUM ~57 min). 45 min la coupait sans la couvrir |

Labels dérivés, par horizon `h ∈ {5,15,60}` :

- `collapse_h` si prix de clôture de la bougie qui contient `t0+h` / prix t0 **≤ 0.05**
- `survivor_h` sinon, avec `max_multiple_h` sur `[t0, t0+h]`
- Sous-types gap/slide **non** redemandés (section 3)

Un même token a **trois** labels. Le primaire pré-enregistré est **15 min** (juste au-dessus du hold médian). 5 et 60 sont secondaires dans le même budget d’essais (section 9).

---

## 2. Labellisation post-hoc vs temps réel

### Décision

| Moment | Quoi | Appels |
|--------|------|--------|
| **t0 seulement** | Features as_of + **1** quote de vente de référence **10 USD** (Jupiter, lecture) | 1 quote / token |
| **Après coup** | Série OHLCV (et réserves pool si l’endpoint les donne dans le même objet) lue **une fois à t0+60 min** | 1 fetch / token |
| Temps réel continu | **aucun** | 0 |

Les labels 5 et 15 se **lisent dans la série 60 min**, pas par des polls séparés.

### OHLCV GeckoTerminal (**H**, pas de sondage réseau ici)

- Granularité publique usuelle : **bougies ≥ 1 min**. Suffisant pour un label **de clôture** à 5/15/60 min. **Insuffisant** pour gap/slide intra-minute — et ce n’est plus l’objectif (autopsie déjà faite).
- Règle figée : `collapse_h` utilise le **close** de la bougie `t0+h`, pas le low (le low reste descriptif, hors primaire).
- **Pré-migration pump.fun** : Gecko indexe des **pools DEX**. La bonding curve n’est en général **pas** un pool Gecko. **H** : couverture OHLCV pré-migration **faible ou nulle**. Le pilote doit publier le taux de bougies manquantes **pré vs post**. Si pas de bougie : label `unpriced_h`, **jamais** collapse inventé.
- Réserves de pool : même limite (pas de pool ⇒ pas de réserve). Utile en post-migration comme contrôle de liquidité, pas comme substitut pré-migration.

### Quote 10 USD à t0

Une seule vente simulée en lecture (pas d’envoi). Sert de référence « peut-on sortir 10 USD maintenant », horodatée `as_of=t0`. Ce n’est pas un chemin de marks.

### Appels / jour (**V** débit, **H** tant que le mix pré/post n’est pas mesuré)

**V** corpus : **≈1212 detect / jour** (7467 detect / 147.8 h).

| Poste | Formule | / jour si 100 % des detect |
|-------|---------|----------------------------|
| Discover Gecko | **0 en plus** si le collecteur **réutilise** les detect déjà payés par le SCAN PAPER (lecture du flux, pas un 2e scan) | 0 |
| Quote Jupiter 10 USD | 1 × N | **≤ 1212** |
| OHLCV 60 min (contient 5 et 15) | 1 × N | **≤ 1212** |
| Rafale 5 s | supprimée | **0** |
| **Total ajouté** | | **≤ ~2400** appels/jour |

Avant (v1, marks 30 s × 45 min) : ~**1.1×10⁵** quotes/jour. v2 ÷ **~50**.

Si le pilote montre que la réutilisation du SCAN est impossible, un discover propre s’ajoute et doit être **re-chiffré avant** la collecte longue (pas maintenant).

---

## 3. Rafale 5 s — supprimée

L’autopsie a déjà établi le motif GAP (9/11) sur marks ~2 s. Le label prospectif est un **close d’horizon**, pas une reconstitution du gap. Aucune rafale. La rallumer exigerait un chiffre nouveau (ex. un objectif gap/slide **prospectif** explicite) — il n’y en a pas.

---

## 4. Rate limit partagé (même IP, mêmes services)

PAPER et le collecteur **partagent** Gecko et Jupiter.

| Règle | Détail |
|-------|--------|
| Plafond **combiné** par service | Un seul compteur (PAPER + LAB). Valeurs **mesurées au pilote**, pas inventées ici |
| Priorité | **MARK PAPER absolu**. Le collecteur ne quote que si le budget restant du plafond combiné, après réserve MARK, est > 0 |
| 429 | **Arrêt automatique du collecteur** au premier 429 qui lui est imputable. PAPER continue. Reprise = GO humain |
| Discover | Pas de 2e scan si les detect PAPER couvrent l’univers |

---

## 5. RPC phase 1 — sans clé

Endpoints **publics** seulement. Le pilote mesure couverture et latence. Pas de clé dans l’environnement.

| Besoin | Sans clé | Impossible sans clé / indexeur payant |
|--------|----------|----------------------------------------|
| Mint authority, freeze authority **au slot courant** | `getAccountInfo` | État **historique** exact à un slot passé (RPC archive) |
| Top comptes (souvent top 20, pas « tous les holders ») | `getTokenLargestAccounts` | Distribution complète, top10 % fiable si les comptes sont des pools/programmes |
| Historique créateur | `getSignaturesForAddress` paginé, **plafonné** | Réputation indexée, âge créateur en un appel, DAS parsé (Helius) |
| LP burn / lock | Plusieurs `getAccountInfo` si les adresses sont connues | Score rugcheck, webhooks, débit garanti |
| Snapshot holders **après** le collapse relu comme t0 | interdit de toute façon (Y81) | — |

Sans clé : débit faible, 429 fréquents, pas d’archive. Tout ce qui échoue = `missing`, pas une imputation.

---

## 6. Indépendance = wallet créateur

L’unité n’est **pas** le mint. Plusieurs mints du même créateur = **un** cluster.

`n ≈ 385` reste le nombre de **clusters** pour un IC 95 % à ±5 points (p≈0.5, 1 observation par créateur).

**V** : le snapshot detect ne porte pas le créateur de façon exploitable ici → **k = mints / créateur inconnu**.

Jours ≈ `385 × (nombre de buckets) × k / 1212`.

| Hypothèse | Buckets | k=1 (**H** plancher) | k=3 (**H**) | k=5 (**H**) |
|-----------|---------|----------------------|-------------|-------------|
| H-AGE | 4 (âge) | ~1.3 j | ~4 j | ~6.5 j |
| H-LIQ | 3 | ~1.0 j | ~3 j | ~5 j |
| H-HOLDERS | 2 (seuil t0) | ~0.6 j | ~2 j | ~3 j |
| H-DEV | 2 | ~0.6 j | ~2 j | ~3 j |

Le pilote **mesure k**. Tant que k n’est pas mesuré, la durée de collecte complète n’est pas un engagement. Les jours ci-dessus sont des scénarios, pas une prévision.

---

## 7. Compte d’exécution — GO 2026-11-26

Le pilote **n’est plus conditionné** au test ACL / compte dédié. Il tourne sous le **compte Windows habituel**. Aucune permission Windows n’est modifiée. ISO-02 reste **non résolu** (pas une isolation OS).

Protections applicatives à la place :

- le code du collecteur ne cite pas le dépôt opérationnel, `.env`, le dossier seed, ni des clés ;
- firewall Python du LAB actif au lancement ;
- écritures uniquement dans `artemis-v2-lab/observe/pilot24/` ;
- tests : refus d’écriture hors ce dossier, absence de lecture de secrets.

---

## 8. Pilote 24 h

Objectifs (mesures, pas un edge) :

- quotas réels Gecko / Jupiter / RPC public (req/min avant 429) ;
- % tokens avec OHLCV à 5/15/60, **séparé pré-migration vs post** ;
- % t0 avec âge, liq, autorité mint/freeze, top comptes, créateur ;
- k observé ;
- nombre de 429.

Arrêt immédiat si : 429 imputable au collecteur, MARK PAPER ralenti, écriture sous `bot-pc`, secret présent, quote autre que la référence 10 USD.

À la fin des 24 h : **décision humaine** avant toute collecte longue. Le pilote ne prolonge pas tout seul.

---

## 9. Pré-enregistrement figé

Famille d’essais **m = 4** (Holm α=0.05). Pas d’essai ajouté sans nouveau pré-registre.

| ID | H0 à rejeter | Primaire | Secondaire |
|----|--------------|----------|------------|
| H-AGE | taux collapse_15 identique entre buckets d’âge t0 | collapse_15 | collapse_5, collapse_60 |
| H-HOLDERS | idem selon top comptes **t0 seulement** | collapse_15 | — |
| H-DEV | idem selon part dev **t0** | collapse_15 | — |
| H-LIQ | idem selon liq t0 | collapse_15 | — |

Métriques :

- taux collapse_15 par bucket, IC par **cluster créateur**, comparé à **c\*≈0.36** (référence, pas un seuil de trade) ;
- rétention des gagnants : part des non-collapse_15 avec `max_multiple_15 ≥ 1.30`.

Split : chronologique. **Holdout scellé = les 2 derniers jours calendaires** du pilote+collecte, non utilisés pour choisir buckets ni seuils. Y1–Y81 = développement, pas holdout.

Features holders/dev lues après t0 = **exclues** (Y81 : biais post-rug, pas de top1 t0).

---

## 10. GO humains — coût chiffré

| # | GO | Coût max autorisé par ce document | Sans ce GO |
|---|-----|-----------------------------------|------------|
| 1 | Isolation OS | **levée pour ce pilote** — compte habituel, pas d’ACL | — |
| 2 | Pilote 24 h | **GO 2026-11-26** : quotes t0 / +15 / +60, **≤ 1212**/jour, arrêt au 1er 429, MARK prioritaire | lancé par l’utilisateur |
| 3 | RPC public phase 1 | appels lecture seuls, **sans clé** ; plafond = celui mesuré avant 429 au pilote | holders/autorité = missing |
| 4 | Après pilote | collecte longue seulement si k, couverture pré-migration et plafond combiné sont **écrits** ; durée = table section 6 avec le **k mesuré** | pas d’extension automatique |
| 5 | Non-objectifs | 0 | pas d’achat, pas de wallet, pas de filtre PAPER, pas de Phase 9, pas de rafale |

Coût v1 (~1.1×10⁵ quotes/jour) est **retiré**.

---

## STOP
