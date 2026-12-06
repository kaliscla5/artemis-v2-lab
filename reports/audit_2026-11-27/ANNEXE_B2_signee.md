# Annexe B2 : pré-enregistrement des clôtures après la relance
À signer par Kalis **avant** que quiconque voie les résultats des clôtures après la relance du 25/11.

Procédure :
1. Kalis remplit les blancs et signe.
2. Kalis enregistre ce fichier sous le nom `ANNEXE_B2_signee.md` dans DOSSIER_AUDIT, encodé en UTF-8, sans le modifier ensuite.
3. Kalis calcule son SHA-256 avec `Get-FileHash -Algorithm SHA256 <chemin>` et le recopie dans la ligne `SHA256_ANNEXE` du prompt d'audit.

Toute modification du fichier après le calcul du hash ferme B2 : c'est voulu.

---

## 1. Population qui décide
- **Les règles de décision portent sur une seule population :** toutes les clôtures postérieures au 25/11 00:12 UTC dont l'exécution a une **config identique au PID 9396** (le verdict de l'audit, partie A3), en excluant les trades `outage_affected` et les trades sans données suffisantes.
- Le combo et le hors-combo sont rapportés à part, **à titre descriptif seulement** : ils ne déclenchent aucune décision.
- **Si aucune exécution n'a une config identique au PID 9396** (par exemple avec un kill à 4 au lieu de 6), ou si l'identité est inconnue, cette annexe **ne s'applique pas**. On ouvre alors une nouvelle ère avec un nouveau pré-enregistrement, et B2 reste à son minimum.

## 2. Métriques
- **Critère principal :** le taux d'effondrement c, c'est-à-dire n(multiple ≤ 0.05) / n, avec un IC 90 % de Wilson.
- **Seuil de comparaison :** c\*_net = (S − 1 − k) / (S − C), calculé en B1 sur (a+b), avec la valeur de k fixée ci-dessous.
- **Critère secondaire :** le PnL proxy total, avec un IC 90 % par bootstrap **groupé par mint** (on tire des mints avec remise, et tous les trades d'un mint tiré sont gardés ; 10 000 rééchantillonnages, graine 20261127).
- **Valeur de k :** elle n'est fixée qu'à un seul endroit, la ligne `K_KALIS` du prompt d'audit. Si cette ligne est vide, on prend l'estimation de B1, sinon 0.10. Cette annexe ne fixe aucune valeur de k.

## 3. Règles de décision (figées d'avance)
- **Taille minimale :** si n < 30 dans la population qui décide, il n'y a aucune décision et la règle 3c s'applique. Seule exception : le cas c\*_net ≤ 0 de la règle 3a, qui ne dépend pas de l'échantillon après la relance.
- **Ordre d'application :** on teste d'abord 3a, puis 3b, puis 3c.
- **3a. Non rentable :** au moins une des trois conditions suivantes est remplie :
  - la borne basse de l'IC 90 % de c est au-dessus de c\*_net ;
  - **ou** la borne haute de l'IC 90 % du PnL proxy est sous 0 ;
  - **ou** c\*_net ≤ 0 (si S ≤ 1 + k, la stratégie ne couvre pas ses coûts même sans aucun effondrement). Dans ce cas, la règle 3a s'applique directement, quel que soit n.
  **Alors** la stratégie V1 actuelle est déclarée non rentable. On ne règle aucun seuil de V1, et le travail continue sur le collecteur et le filtre anti-rug (phases 1 à 3 du plan 07). Kalis décide du maintien de PAPER, uniquement comme flux de données.
- **3b. Favorable :** la borne haute de l'IC 90 % de c est sous c\*_net, **et** la borne basse de l'IC du PnL proxy est au-dessus de 0.
  **Alors** ce n'est toujours pas une preuve, car l'échantillon a été partiellement vu sur le tableau de bord. La seule conséquence est d'autoriser un forward pré-enregistré dédié (phase 5), sans aucun passage au réel.
- **3c. Non concluant :** aucun des deux cas précédents, ou n < 30.
  **Alors** on ne change rien et on ne tire aucune conclusion. **Aucune lecture intermédiaire** n'est faite : l'échantillon est complété par les trades futurs de la même population, et une seule nouvelle lecture a lieu à n = 100, avec exactement les mêmes règles 3a et 3b. Si le résultat est encore non concluant à n = 100, la stratégie est traitée comme non rentable (règle 3a).

## 4. Interdits
- Changer de seuil, de population, de métrique, de k ou de règle après avoir vu un résultat.
- Utiliser cet échantillon pour chercher un filtre ou régler un paramètre. Il sert une seule fois, à cette lecture (et à celle de n = 100 dans le cas 3c).

---

Signé : Kalis, le 2026-11-27 à 22 h 32 (heure de Paris)
