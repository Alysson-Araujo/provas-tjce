# Geracao de questoes com Gemini (Fase 7)

## 1) Configurar .env

Adicione no `.env`:

```env
GEMINI_API_KEY=<SUA_CHAVE_GEMINI>
GEMINI_MODEL=gemini-2.5-flash

GEN_EDITAL_REF=TJCE_2026_F06
GEN_CARGO_CODE=F06
GEN_TOPIC_LIMIT=0
GEN_QUESTIONS_PER_TOPIC=5
GEN_EXAMPLES_PER_TOPIC=8
GEN_DISCIPLINA_ALLOWLIST=
GEN_SKIP_EXISTING_TOPIC=true
GEN_TIMEOUT_SEC=90
```

## 2) Garantir base ETL pronta

```bash
venv/bin/python run_etl.py --phase 0,1,2,3,5,6
```

## 3) Gerar questoes novas

```bash
venv/bin/python run_etl.py --phase 7
```

## 4) O que a fase 7 faz

- Busca topicos de `topics` por `GEN_EDITAL_REF`
- Aplica filtro de disciplina conforme cargo (padrao `F06`) ou `GEN_DISCIPLINA_ALLOWLIST`
- Busca exemplos reais FCC de `questions` (source_type=`original`, 5 alternativas)
- Monta prompt few-shot por topico
- Chama Gemini API
- Valida/normaliza resposta em JSON
- Salva questoes em `questions` com `source_type="generated"`
- Registra metadados da execucao em `generation_runs`

## 5) Estrategia para evitar retrabalho

Com `GEN_SKIP_EXISTING_TOPIC=true`, se ja existir questao gerada para um topico,
a fase 7 pula esse topico automaticamente.

## 6) Consultas uteis

Total de questoes geradas:

```javascript
db.questions.countDocuments({ source_type: "generated" })
```

Ultimas execucoes:

```javascript
db.generation_runs.find().sort({ created_at: -1 }).limit(20)
```

Geradas por topico:

```javascript
db.questions.aggregate([
  { $match: { source_type: "generated" } },
  { $group: { _id: "$taxonomy.assunto", n: { $sum: 1 } } },
  { $sort: { n: -1 } }
])
```
