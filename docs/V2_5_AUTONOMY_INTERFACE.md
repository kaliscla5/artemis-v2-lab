# V2.5 AUTONOMY INTERFACE — préparation seulement

**Ne commence pas V2.5.** Ce document = contrat d’interface pour plus tard.

---

## 1. Capacités cibles (futures)

| Capacité | Entrée V2.4 | Sortie attendue V2.5 |
|----------|-------------|----------------------|
| Analyser trades | books + confirmed_pnl | error taxonomy |
| Identifier erreurs | labels + regime | `error_class` |
| Générer hypothèses | registry Y* + gaps | `hypothesis_draft` |
| Réutiliser connaissances | HISTORICAL_KNOWLEDGE_REGISTRY | retrieval filtrée |
| Proposer expériences | STAT protocol | ticket LAB pré-enregistré |
| Comparer stratégies | A/B/C/D metrics | report champion/challenger |
| Détecter dérives | drift module | alert descriptive |
| Éliminer hyp. faibles | registry verdicts | archive `rejected_with_reason` |
| Recommandations | human-readable | **jamais** auto-apply ops |

---

## 2. Contrats API (stubs conceptuels)

```
POST /lab/hypothesis/register   → experiment_id (LAB)
POST /lab/experiment/run        → metrics + verdict (offline)
GET  /lab/model/list            → registry
POST /lab/shadow/predict        → lab jsonl only
POST /ops/promote               → REQUIRES human signature ; Phase 9 gate
```

`/ops/promote` : **hard deny** tant que Phase 9 interdite / pas de GO.

---

## 3. Garde-fous

- LLM propose ; **humain** valide.  
- Pas de contournement sizing / combo / gates / protections.  
- Pas d’accès secrets.  
- Pas d’API trading réelle.  
- ISO-02 : autonomie ≠ isolation OS.

---

## 4. Ce que V2.4 livre pour V2.5

- Feature/label contracts  
- Validation protocol  
- Model registry schema  
- Knowledge registry  
- Financial metrics set  
- Shadow prediction path (design)

V2.5 branchera l’orchestrateur d’évolution **après** GO distinct.
