# Addendum — avancer (2026-11-27)

## Statut
- Rapport principal : `AUDIT_2026-11-27.md` (B2 minimum).
- Annexe B2 : **toujours non signée** → B2 complète **fermée**.
- Livrables ajoutés : `B1_TRADES.md`, `B1_CARTE.md`.

## Pour débloquer B2 complète (Kalis)
1. Signer `ANNEXE_B2_A_SIGNER.md` (nom + date + heure Paris).
2. Enregistrer UTF-8 comme `ANNEXE_B2_signee.md` dans ce dossier.
3. `shasum -a 256 ANNEXE_B2_signee.md` → coller dans le prompt `SHA256_ANNEXE`.
4. Relancer Cursor sur le prompt avec `DOSSIER_AUDIT` = ce chemin.

**Note audit A3 :** même signée, la population décidante exige config **identique PID 9396**. L’ère Mac actuelle (kill_streak=0, MIN_LIQ=15000) est **non identique** → l’annexe §1 dit alors qu’elle ne s’applique pas ; il faudrait une nouvelle ère / nouveau pré-enregistrement.

## Prochaines lectures RO possibles (sans toucher PAPER)
- Snapshot cash à partir des archives `demo_state_*` horodatées (pas à 00:11:55 exact).
- Inventaire drift modules vs PIN (déjà partiel).
- Pas de B2 métriques post-00:12 tant que B2 complète fermée.
