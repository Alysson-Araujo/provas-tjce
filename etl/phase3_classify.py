"""
Fase 3 — Classificação automática por tópico do edital

Algoritmo:
  1. Carrega todos os tópicos da coleção `topics`
  2. Para cada questão sem taxonomy.classification_status:
     a. Concatena text + alternatives[*].text
     b. Para cada tópico, soma pesos dos keywords presentes (peso proporcional
        ao tamanho da keyword: ≥8 chars → 2pts, ≥4 → 1pt, <4 → 1pt com word-boundary)
     c. Atribui o tópico com maior score (mínimo: 1pt)
     d. Registra classification_status = "matched" | "unmatched"
  3. Imprime distribuição por disciplina ao final

Idempotente: só processa questões onde taxonomy.classification_status = null.
Para re-classificar tudo: db.questions.updateMany({}, {$unset: {"taxonomy.classification_status":1}})
"""

import re
from datetime import datetime, timezone

from pymongo import UpdateOne

from db.client import get_db

BATCH_SIZE = 500
MIN_SCORE  = 1          # score mínimo para considerar match


# ─── Scoring ─────────────────────────────────────────────────────────────────


def _score_topic(text_lower: str, keywords: list[str]) -> int:
    """
    Retorna score de afinidade entre texto e lista de keywords.
    Palavras mais longas valem mais (são mais específicas).
    """
    score = 0
    for kw in keywords:
        kw_l = kw.lower()
        if len(kw_l) >= 8:
            # Keyword longa → altamente específica → peso 2
            if kw_l in text_lower:
                score += 2
        elif len(kw_l) >= 4:
            # Keyword média → peso 1
            if kw_l in text_lower:
                score += 1
        else:
            # Keyword curta → word-boundary para evitar falso-positivo
            if re.search(r"\b" + re.escape(kw_l) + r"\b", text_lower):
                score += 1
    return score


def _build_search_text(doc: dict) -> str:
    """Concatena enunciado + texto de todas as alternativas, em lowercase."""
    parts = [doc.get("text", "")]
    for alt in doc.get("alternatives", []):
        parts.append(alt.get("text", ""))
    return " ".join(parts).lower()


# ─── Runner ───────────────────────────────────────────────────────────────────


def run() -> None:
    db  = get_db()
    now = datetime.now(timezone.utc)

    # ── Carrega tópicos ───────────────────────────────────────────────────────
    topics = list(db.topics.find({}, {"_id": 1, "disciplina": 1, "assunto": 1, "keywords": 1}))
    if not topics:
        print("[Fase 3] Nenhum tópico encontrado. Execute a fase 6 antes.")
        return
    print(f"[Fase 3] {len(topics)} tópicos carregados.")

    # ── Questões pendentes ────────────────────────────────────────────────────
    query = {"taxonomy.classification_status": {"$exists": False}}
    total = db.questions.count_documents(query)
    print(f"[Fase 3] {total} questões pendentes de classificação.")

    if total == 0:
        print("[Fase 3] Nada a fazer.")
        _print_distribution(db)
        return

    # ── Processamento em lotes ────────────────────────────────────────────────
    processed = matched = unmatched = 0
    bulk_ops: list[UpdateOne] = []

    cursor = db.questions.find(
        query,
        {"_id": 1, "text": 1, "alternatives": 1},
        batch_size=BATCH_SIZE,
    )

    for doc in cursor:
        search_text = _build_search_text(doc)

        # Encontra o tópico com maior score
        best_topic = None
        best_score = 0
        for t in topics:
            score = _score_topic(search_text, t.get("keywords", []))
            if score > best_score:
                best_score = score
                best_topic = t

        if best_topic and best_score >= MIN_SCORE:
            taxonomy_update = {
                "taxonomy.disciplina":           best_topic["disciplina"],
                "taxonomy.assunto":              best_topic["assunto"],
                "taxonomy.topico_edital":        best_topic["assunto"],
                "taxonomy.topic_id":             best_topic["_id"],
                "taxonomy.classification_status": "matched",
                "taxonomy.classification_score":  best_score,
            }
            matched += 1
        else:
            taxonomy_update = {
                "taxonomy.classification_status": "unmatched",
                "taxonomy.classification_score":  best_score,
            }
            unmatched += 1

        bulk_ops.append(
            UpdateOne(
                {"_id": doc["_id"]},
                {"$set": {**taxonomy_update, "updated_at": now}},
            )
        )
        processed += 1

        if len(bulk_ops) >= BATCH_SIZE:
            db.questions.bulk_write(bulk_ops, ordered=False)
            bulk_ops = []
            pct = processed / total * 100
            print(f"  ... {processed:>5}/{total}  ({pct:.0f}%)  "
                  f"matched={matched}  unmatched={unmatched}")

    if bulk_ops:
        db.questions.bulk_write(bulk_ops, ordered=False)

    # ── Resumo ────────────────────────────────────────────────────────────────
    match_pct   = matched   / processed * 100 if processed else 0
    unmatch_pct = unmatched / processed * 100 if processed else 0

    print(f"\n[Fase 3] Concluído: {processed} questões processadas.")
    print(f"  Classificadas : {matched:>5}  ({match_pct:.1f}%)")
    print(f"  Sem match     : {unmatched:>5}  ({unmatch_pct:.1f}%)")

    _print_distribution(db)


def _print_distribution(db) -> None:
    pipeline = [
        {"$match": {"taxonomy.disciplina": {"$ne": None}}},
        {"$group": {"_id": "$taxonomy.disciplina", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
    ]
    rows = list(db.questions.aggregate(pipeline))
    if not rows:
        return
    total = sum(r["count"] for r in rows)
    print(f"\n  Distribuição por disciplina ({total} questões classificadas):")
    for row in rows:
        bar = "█" * (row["count"] * 30 // total)
        print(f"    {row['_id']:<38} {row['count']:>5}  {bar}")
