"""
Fase 5 — Atualização de stats derivadas em exams

Recalcula os contadores em exams.stats via aggregation pipeline,
consultando a coleção questions sem carregar dados em memória.
"""

from db.client import get_db


def run() -> None:
    db = get_db()

    pipeline = [
        # Junta cada exam com suas questões
        {
            "$lookup": {
                "from":         "questions",
                "localField":   "_id",
                "foreignField": "exam_id",
                "as":           "_qs",
            }
        },
        # Recalcula stats a partir das questões
        {
            "$set": {
                "stats.question_count": {"$size": "$_qs"},

                "stats.questions_with_embedding": {
                    "$size": {
                        "$filter": {
                            "input": "$_qs",
                            "cond":  {"$ne": ["$$this.embedding", None]},
                        }
                    }
                },

                "stats.questions_reviewed": {
                    "$size": {
                        "$filter": {
                            "input": "$_qs",
                            "cond":  {"$ne": ["$$this.review_status", "pending"]},
                        }
                    }
                },

                "stats.questions_approved": {
                    "$size": {
                        "$filter": {
                            "input": "$_qs",
                            "cond":  {"$eq": ["$$this.review_status", "approved"]},
                        }
                    }
                },
            }
        },
        # Remove o campo temporário de join antes de escrever
        {"$unset": "_qs"},
        # Atualiza (merge) cada exam in-place
        {
            "$merge": {
                "into":           "exams",
                "on":             "_id",
                "whenMatched":    "merge",
                "whenNotMatched": "discard",
            }
        },
    ]

    # Força execução do cursor (aggregate é lazy)
    list(db.exams.aggregate(pipeline))

    total = db.exams.count_documents({})
    print(f"[Fase 5] Stats atualizadas em {total} exam(s).")
