"""
Fase 7 - Geracao de questoes novas com Gemini (RAG-lite)

Objetivo:
  - Usar questoes FCC ja armazenadas como exemplos de estilo
  - Gerar questoes novas por topico do edital
  - Salvar em questions com source_type="generated"
  - Registrar cada execucao em generation_runs

Configuracao via .env:
  GEMINI_API_KEY=<sua-chave>
  GEMINI_MODEL=gemini-2.5-flash

  GEN_EDITAL_REF=TJCE_2026_F06
  GEN_CARGO_CODE=F06
  GEN_TOPIC_LIMIT=0                  # 0 = sem limite
  GEN_QUESTIONS_PER_TOPIC=5
  GEN_EXAMPLES_PER_TOPIC=8
  GEN_DISCIPLINA_ALLOWLIST=          # csv opcional, ex: "Língua Portuguesa,Banco de Dados"
  GEN_SKIP_EXISTING_TOPIC=true       # nao gera de novo se ja houver generated no topico
  GEN_TIMEOUT_SEC=90
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

import requests

from db.client import get_db


GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"[Fase 7] Aviso: {name} invalido ({raw!r}); usando {default}.")
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_list(name: str) -> list[str]:
    raw = os.environ.get(name, "")
    if not raw.strip():
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def _default_allowlist_for_cargo(cargo_code: str) -> list[str]:
    code = cargo_code.strip().upper()
    if code != "F06":
        return []

    # F06 - Analista Judiciario TI (Sistemas)
    return [
        "Língua Portuguesa",
        "Raciocínio Lógico",
        "Engenharia de Software",
        "Desenvolvimento de Sistemas",
        "Banco de Dados",
        "Redes de Computadores",
        "Sistemas Operacionais",
        "Segurança da Informação",
        "Governança e Gestão de TI",
        "Legislação de TI",
        "Direito Constitucional",
        "Direito Administrativo",
    ]


def _extract_text_from_gemini_payload(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for cand in payload.get("candidates", []):
        content = cand.get("content", {})
        for part in content.get("parts", []):
            txt = part.get("text")
            if txt:
                chunks.append(txt)
    return "\n".join(chunks).strip()


def _extract_json_from_text(raw: str) -> dict[str, Any]:
    text = raw.strip()

    # Remove fence markdown se vier.
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    # Tentativa direta.
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    # Fallback: pega o primeiro objeto JSON valido dentro do texto.
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    raise ValueError("Resposta do LLM nao contem JSON valido")


def _normalize_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """Valida e normaliza 1 questao gerada pelo LLM."""
    text = str(item.get("text", "")).strip()
    if not text:
        return None

    raw_alts = item.get("alternatives")
    alt_map: dict[str, str] = {}

    if isinstance(raw_alts, dict):
        for k, v in raw_alts.items():
            key = str(k).strip().lower()
            if key in {"a", "b", "c", "d", "e"}:
                alt_map[key] = str(v).strip()
    elif isinstance(raw_alts, list):
        for row in raw_alts:
            if not isinstance(row, dict):
                continue
            key = str(row.get("label", "")).strip().lower()
            val = str(row.get("text", "")).strip()
            if key in {"a", "b", "c", "d", "e"}:
                alt_map[key] = val

    labels = ["a", "b", "c", "d", "e"]
    if any(not alt_map.get(lb) for lb in labels):
        return None

    official = str(
        item.get("official_answer")
        or item.get("answer")
        or item.get("gabarito")
        or ""
    ).strip().lower()
    if official not in set(labels):
        return None

    alternatives = [{"label": lb, "text": alt_map[lb]} for lb in labels]
    return {
        "text": text,
        "alternatives": alternatives,
        "official_answer": official,
        "rationale": str(item.get("rationale", "")).strip() or None,
    }


def _sample_examples(db, topic_id, disciplina: str, size: int) -> list[dict]:
    """
    Busca exemplos FCC de alta confianca.
    Prioriza questoes ja classificadas no topico.
    """
    if size <= 0:
        return []

    base_match = {
        "source_type": "original",
        "extraction_confidence": 0.97,
        "$expr": {"$eq": [{"$size": "$alternatives"}, 5]},
    }

    # 1) Primeiro tenta por topic_id
    top_match = dict(base_match)
    top_match["taxonomy.topic_id"] = topic_id
    examples = list(db.questions.aggregate([
        {"$match": top_match},
        {"$sample": {"size": size}},
    ]))

    if len(examples) >= size:
        return examples[:size]

    # 2) Completa por disciplina se faltar.
    missing = size - len(examples)
    used_ids = [e["_id"] for e in examples]

    disc_match = dict(base_match)
    disc_match["taxonomy.disciplina"] = disciplina
    if used_ids:
        disc_match["_id"] = {"$nin": used_ids}

    extras = list(db.questions.aggregate([
        {"$match": disc_match},
        {"$sample": {"size": missing}},
    ]))
    return examples + extras


def _examples_to_prompt(examples: list[dict]) -> str:
    if not examples:
        return "(Sem exemplos disponiveis para few-shot)"

    lines: list[str] = []
    for i, q in enumerate(examples, start=1):
        lines.append(f"[EXEMPLO {i}]")
        lines.append(f"Enunciado: {q.get('text', '').strip()}")
        for alt in q.get("alternatives", []):
            lines.append(f"{alt.get('label', '').lower()}) {alt.get('text', '').strip()}")
        lines.append(f"Gabarito: {q.get('answer_key', {}).get('official', '')}")
        lines.append("")
    return "\n".join(lines).strip()


def _build_prompt(topic: dict, examples: list[dict], n_questions: int) -> str:
    subtopics = topic.get("subtopicos") or []
    keywords = topic.get("keywords") or []

    return (
        "Voce e um elaborador especialista da banca FCC.\n"
        "Sua tarefa e criar questoes novas, realistas e ineditas, mantendo estilo FCC.\n\n"
        "REGRAS OBRIGATORIAS:\n"
        "1) Gerar exatamente {n} questoes de multipla escolha.\n"
        "2) Cada questao com 5 alternativas: a,b,c,d,e.\n"
        "3) Exatamente 1 alternativa correta por questao.\n"
        "4) Nao copiar frases dos exemplos; use-os apenas como referencia de estilo.\n"
        "5) Nivel de dificuldade intermediario a avancado, foco em interpretacao/aplicacao.\n"
        "6) Linguagem em portugues do Brasil, padrao formal de prova de concurso.\n"
        "7) Evitar pegadinhas absurdas, ambiguidades e temas fora do edital.\n\n"
        "CONTEXTO DO TOPICO:\n"
        f"- Disciplina: {topic.get('disciplina')}\n"
        f"- Assunto: {topic.get('assunto')}\n"
        f"- Subtopicos: {', '.join(subtopics) if subtopics else '(nao informado)'}\n"
        f"- Keywords: {', '.join(keywords) if keywords else '(nao informado)'}\n\n"
        "EXEMPLOS REAIS FCC (BASE DE ESTILO):\n"
        f"{_examples_to_prompt(examples)}\n\n"
        "FORMATO DE SAIDA (OBRIGATORIO):\n"
        "Retorne SOMENTE JSON valido (sem markdown), no formato:\n"
        "{\n"
        '  "questions": [\n'
        "    {\n"
        '      "text": "...",\n'
        '      "alternatives": {"a": "...", "b": "...", "c": "...", "d": "...", "e": "..."},\n'
        '      "official_answer": "a",\n'
        '      "rationale": "..."\n'
        "    }\n"
        "  ]\n"
        "}\n"
    ).format(n=n_questions)


def _call_gemini(model: str, api_key: str, prompt: str, timeout_sec: int) -> dict[str, Any]:
    url = GEMINI_ENDPOINT.format(model=model)
    params = {"key": api_key}
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.4,
            "topP": 0.9,
            "responseMimeType": "application/json",
        },
    }

    res = requests.post(url, params=params, json=payload, timeout=timeout_sec)
    if res.status_code >= 400:
        raise RuntimeError(f"Gemini HTTP {res.status_code}: {res.text[:400]}")
    return res.json()


def run() -> None:
    db = get_db()
    now = datetime.now(timezone.utc)

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()

    if not api_key:
        print("[Fase 7] GEMINI_API_KEY nao encontrado no .env.")
        print("         Configure a chave para habilitar a geracao com Gemini.")
        return

    edital_ref = os.environ.get("GEN_EDITAL_REF", "TJCE_2026_F06").strip()
    cargo_code = os.environ.get("GEN_CARGO_CODE", "F06").strip()
    topic_limit = _env_int("GEN_TOPIC_LIMIT", 0)
    q_per_topic = _env_int("GEN_QUESTIONS_PER_TOPIC", 5)
    ex_per_topic = _env_int("GEN_EXAMPLES_PER_TOPIC", 8)
    timeout_sec = _env_int("GEN_TIMEOUT_SEC", 90)
    skip_existing = _env_bool("GEN_SKIP_EXISTING_TOPIC", True)
    allowlist = _env_list("GEN_DISCIPLINA_ALLOWLIST")
    if not allowlist:
        allowlist = _default_allowlist_for_cargo(cargo_code)

    if q_per_topic <= 0:
        print("[Fase 7] Nada a fazer: GEN_QUESTIONS_PER_TOPIC <= 0")
        return

    topic_query = {"edital_ref": edital_ref}
    topic_cursor = db.topics.find(topic_query).sort([("disciplina", 1), ("assunto", 1)])
    if topic_limit > 0:
        topic_cursor = topic_cursor.limit(topic_limit)

    topics = list(topic_cursor)
    if not topics:
        print(f"[Fase 7] Nenhum topico encontrado para edital_ref={edital_ref!r}")
        return

    if allowlist:
        allowset = {x.lower() for x in allowlist}
        before = len(topics)
        topics = [t for t in topics if str(t.get("disciplina", "")).lower() in allowset]
        print(f"[Fase 7] Filtro de disciplinas ativo ({len(topics)}/{before})")
        if not topics:
            print("[Fase 7] Nenhum topico restou apos filtro de disciplinas.")
            return

    print(
        f"[Fase 7] Topicos: {len(topics)} | "
        f"model={model} | q/topico={q_per_topic} | ex/topico={ex_per_topic}"
    )

    total_inserted = 0
    skipped = 0
    failures = 0

    for topic in topics:
        topic_id = topic["_id"]
        disciplina = topic.get("disciplina", "")
        assunto = topic.get("assunto", "")

        if skip_existing:
            already = db.questions.count_documents({
                "source_type": "generated",
                "taxonomy.topic_id": topic_id,
            })
            if already > 0:
                skipped += 1
                print(f"  [SKIP] {disciplina} | {assunto} (ja existe(m) {already} generated)")
                continue

        examples = _sample_examples(db, topic_id, disciplina, ex_per_topic)

        run_doc = {
            "schema_version": 1,
            "topic_id": topic_id,
            "status": "running",
            "provider": "gemini",
            "model": model,
            "edital_ref": edital_ref,
            "cargo_code": cargo_code,
            "disciplina": disciplina,
            "assunto": assunto,
            "requested_questions": q_per_topic,
            "examples_count": len(examples),
            "created_at": now,
            "updated_at": now,
        }
        run_id = db.generation_runs.insert_one(run_doc).inserted_id

        try:
            prompt = _build_prompt(topic, examples, q_per_topic)
            payload = _call_gemini(
                model=model,
                api_key=api_key,
                prompt=prompt,
                timeout_sec=timeout_sec,
            )

            raw_text = _extract_text_from_gemini_payload(payload)
            parsed = _extract_json_from_text(raw_text)

            raw_items = parsed.get("questions", [])
            if not isinstance(raw_items, list):
                raise ValueError("JSON sem campo questions (lista)")

            normalized = [
                _normalize_item(item)
                for item in raw_items
                if isinstance(item, dict)
            ]
            normalized = [x for x in normalized if x is not None]

            if not normalized:
                raise ValueError("Nenhuma questao valida apos normalizacao")

            docs = []
            ts = datetime.now(timezone.utc)
            example_ids = [e.get("_id") for e in examples if e.get("_id") is not None]

            for i, item in enumerate(normalized, start=1):
                docs.append({
                    "schema_version": 1,

                    "exam_id": None,
                    "exam_summary": {
                        "orgao": None,
                        "orgao_slug": None,
                        "ano": None,
                        "peso": None,
                        "banca": "FCC-style (LLM)",
                        "cargo_slug": None,
                    },

                    "source_type": "generated",
                    "question_kind": "multiple_choice",
                    "number": i,

                    "text": item["text"],
                    "alternatives": item["alternatives"],
                    "answer_key": {
                        "official": item["official_answer"],
                        "revised": None,
                        "revision_note": item.get("rationale"),
                    },

                    "taxonomy": {
                        "disciplina": disciplina,
                        "assunto": assunto,
                        "subtopico": None,
                        "topico_edital": assunto,
                        "topic_id": topic_id,
                    },

                    "editorial_similarity_fcc": None,
                    "extraction_confidence": 1.0,

                    "review_status": "pending",
                    "quality_score": None,

                    "flags": {
                        "is_ambiguous": False,
                        "is_outdated": False,
                        "has_image": False,
                        "has_table": False,
                        "needs_context": False,
                        "ocr_extracted": False,
                    },

                    "context_window": {
                        "raw_text_before": "",
                        "raw_text_after": "",
                    },
                    "generation_run_id": run_id,
                    "linked_question_ids": example_ids,
                    "embedding": None,

                    "created_at": ts,
                    "updated_at": ts,
                })

            if docs:
                db.questions.insert_many(docs, ordered=False)

            db.generation_runs.update_one(
                {"_id": run_id},
                {"$set": {
                    "status": "completed",
                    "generated_count": len(docs),
                    "updated_at": datetime.now(timezone.utc),
                }}
            )

            total_inserted += len(docs)
            print(f"  [OK] {disciplina} | {assunto} -> {len(docs)} questao(oes) gerada(s)")

        except Exception as exc:
            failures += 1
            db.generation_runs.update_one(
                {"_id": run_id},
                {"$set": {
                    "status": "error",
                    "error": str(exc),
                    "updated_at": datetime.now(timezone.utc),
                }}
            )
            print(f"  [ERRO] {disciplina} | {assunto}: {exc}")

    print(
        f"[Fase 7] Concluido - geradas: {total_inserted} | "
        f"skipped: {skipped} | erros: {failures}"
    )
