from pymongo.database import Database
from pymongo import ASCENDING as ASC, DESCENDING as DESC


def create_all_indexes(db: Database) -> None:

    # ── exams ─────────────────────────────────────────────────────────────────

    db.exams.create_index(
        [("banca", ASC), ("ano", DESC), ("peso", DESC)],
        name="banca_ano_peso",
    )
    db.exams.create_index(
        [("orgao_slug", ASC), ("ano", DESC)],
        name="orgao_ano",
    )
    db.exams.create_index(
        [("extraction.status", ASC)],
        name="extraction_status",
    )
    db.exams.create_index(
        [("extraction.needs_ocr", ASC)],
        name="needs_ocr",
    )
    # SHA256 único e sparse (null não conflita)
    db.exams.create_index(
        [("files.prova.sha256", ASC)],
        unique=True,
        sparse=True,
        name="prova_sha256_unique",
    )

    # ── questions ────────────────────────────────────────────────────────────

    # Hot path 1: filtro por disciplina + status + fonte
    db.questions.create_index(
        [
            ("taxonomy.disciplina", ASC),
            ("review_status", ASC),
            ("source_type", ASC),
        ],
        name="disciplina_status_source",
    )

    # Hot path 2: questões de uma prova em ordem numérica (único por prova)
    db.questions.create_index(
        [("exam_id", ASC), ("number", ASC)],
        unique=True,
        partialFilterExpression={"source_type": "original"},
        name="exam_number_unique_original",
    )

    # Hot path 3: fila de revisão ordenada por confiança de extração
    db.questions.create_index(
        [("review_status", ASC), ("extraction_confidence", DESC)],
        name="review_queue",
    )

    # Hot path 4: tópico + qualidade (RAG: melhores questões por tópico)
    db.questions.create_index(
        [
            ("taxonomy.topic_id", ASC),
            ("quality_score", DESC),
            ("source_type", ASC),
        ],
        name="topic_quality_source",
    )

    # Hot path 5: questões geradas por run (partial: só para generated)
    db.questions.create_index(
        [("generation_run_id", ASC)],
        partialFilterExpression={"source_type": "generated"},
        name="generation_run_generated",
    )

    # Hot path 6: filtro temporal + disciplina (estudo comparativo)
    db.questions.create_index(
        [("exam_summary.ano", DESC), ("taxonomy.disciplina", ASC)],
        name="ano_disciplina",
    )

    # Hot path 7: tipo de questão + status
    db.questions.create_index(
        [("question_kind", ASC), ("review_status", ASC)],
        name="kind_status",
    )

    # ── topics ───────────────────────────────────────────────────────────────

    db.topics.create_index(
        [("edital_ref", ASC), ("disciplina", ASC)],
        name="edital_disciplina",
    )
    # Multikey: cada elemento do array vira uma entrada no índice
    db.topics.create_index(
        [("keywords", ASC)],
        name="keywords_multikey",
    )

    # ── review_logs ──────────────────────────────────────────────────────────

    db.review_logs.create_index(
        [("question_id", ASC), ("created_at", DESC)],
        name="question_created",
    )
    db.review_logs.create_index(
        [("reviewer", ASC), ("created_at", DESC)],
        name="reviewer_created",
    )

    # ── generation_runs ──────────────────────────────────────────────────────

    db.generation_runs.create_index(
        [("topic_id", ASC), ("status", ASC)],
        name="topic_status",
    )
    db.generation_runs.create_index(
        [("created_at", DESC)],
        name="gen_created_at",
    )

    print("[OK] Todos os índices criados/verificados.")
