# B2 complète — application stricte de ANNEXE_B2_signee.md

SHA-256 recalculé (octet près) : `3eb1550252124015f8938b5439b6536bd7c073ccfdf137d452754f29f19b7df4`  
Égal à `SHA256_ANNEXE` / `SHA256_ANNEXE.txt` — **vérifié**.

Signature : Kalis, 2026-11-27 à 22 h 32 (heure de Paris) — **vérifié** dans le fichier.

k = **0.10** (K_KALIS vide ; B1 coûts INCONNU → défaut contrôle).

c\*_net (B1 a+b, k=0.10) = **0.1735783270578499** — **vérifié** `b1_metrics.json`.  
c\*_net ≤ 0 ? **non** → la branche 3a « quel que soit n » via c\*_net ne se déclenche pas.

## Population qui décide (annexe §1)

Critère : clôtures **après 2026-11-25 00:12 UTC**, exécution à **config identique au PID 9396**, hors `outage_affected`, hors données insuffisantes.

Verdict audit A3 :
- Ére Mac actuelle (PID 8027/8028) : config **non identique** (kill_streak 0≠6 ; MIN_LIQ 15000≠3000 ; entrypoint `lancer_demo`≠`lancer_demo_exec`).
- Exécutions Windows post-relance 25/11 → 27/11 : identité config vs 9396 = **inconnu** (pas de fingerprint runtime par clôture ; lanceurs ont divergé au plus tard le 26/11 avec kill=0).

**n_population_décidante = 0**  
→ Annexe §1 : **« cette annexe ne s'applique pas »**.  
→ Pas de calcul de c, IC, PnL bootstrap, ni règles 3a/3b/3c sur un échantillon post-relance.  
→ B2 décisionnelle : **non applicable** ; ouvrir une **nouvelle ère** + **nouveau pré-enregistrement** si lecture sur l’ère Mac (ou toute ère ≠ 9396).

Aucun chiffre de performance post-00:12 n’est publié ici (conforme : sans population décidante, pas de lecture 3a/3b/3c).

## Suite ops (hors modification PAPER)

1. Rédiger `ANNEXE_B2_MAC_ERA.md` (pré-enregistrement neuf) pour la config hash `3ba4befa…` / kill=0 / MIN_LIQ=15000.  
2. Ne pas réutiliser la présente annexe pour décider sur l’ère Mac.
