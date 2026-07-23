"""
Fase 2 — Extração de texto e questões → coleção questions

Para cada exam com extraction.status = "pending":
  1. Extrai texto nativo com pdfplumber (prova + gabarito)
  2. Se char_count < MIN_CHARS_NATIVE → marca needs_ocr e para (OCR é V2)
  3. Salva artefatos raw_text/ no disco
  4. Parseia gabarito → {numero_padded: letra}
  5. Detecta limites de questões por regex
  6. Para cada questão: extrai enunciado, alternativas, question_kind, confidence
  7. Insere docs em questions (embedding=null)
  8. Atualiza exam com resultado da extração
"""

import re
from datetime import datetime, timezone
from pathlib import Path

from pymongo.errors import BulkWriteError

from db.client import get_db
from utils.pdf_utils import extract_native_text, full_text, save_raw_artifact

# ─── Padrões de parsing ───────────────────────────────────────────────────────
#
# QUESTION_BOUNDARY: linha que começa com número (1-3 dígitos) seguido de
#   pontuação (ponto, hífen ou parêntese) e pelo menos um caractere não-espaço.
#   O (?m) ativa o modo multiline: ^ casa início de cada linha.
#

# Limite superior plausível para número de questão FCC.
# Evita falsos boundaries em referências técnicas quebradas de linha
# (ex: "RFC\n821)", "ISO\n957", etc.).
MAX_REASONABLE_QNUM = 120

# Negative lookahead (?![A-Ea-e][ \t]*(?:\n|$)) impede que linhas de gabarito
# embutido na prova (ex: "001 - B") casem como boundaries de questão.
QUESTION_BOUNDARY = re.compile(r"(?m)^\s*(\d{1,3})\s*[-.)]\s*(?![A-Ea-e][ \t]*(?:\n|$))(?=\S)")

# ALTERNATIVES_RE: linha com letra a-e seguida de pontuação.
# Captura label (grupo 1) e texto da alternativa (grupo 2).
# O \(? cobre o formato FCC "(A) texto" além de "A) texto" e "A. texto".
ALTERNATIVES_RE = re.compile(r"(?m)^\s*\(?([A-Ea-e])\s*[-.)]\s*(.*)")

# Variante sem multiline, usada no parser linha-a-linha para capturar
# continuação de alternativa em múltiplas linhas.
ALTERNATIVE_LINE_RE = re.compile(r"^\s*\(?([A-Ea-e])\s*[-.)]\s*(.*)$")

# Marcador de alternativa em linha corrida (captura casos com mais de uma
# alternativa na mesma linha, ex: "... (C) ... (D) ...").
#
# Duas formas aceitas:
#   1) parentizada: "(A)" (aceita mesmo colada por OCR: "ida(A)")
#   2) token simples: "A)"/"A." no início de token
ALTERNATIVE_INLINE_RE = re.compile(
    r"\(([A-Ea-e])\)\s*|(?<!\S)([A-Ea-e])\s*[-.)]\s*"
)

# GABARITO_RE: par "número + letra" no texto do gabarito.
# Aceita formatos: "01 A", "01. A", "01) A", "01 - A", "1 A", etc.
GABARITO_RE = re.compile(r"(\d{1,3})\s*[-.]?\s*([A-Ea-e])\b")

# Linhas de ruído comuns nos PDFs do PCI/FCC (headers/footers/watermark)
NOISE_LINE_RES = [
    re.compile(r"^\s*pcimarkpci\b", re.IGNORECASE),
    re.compile(r"www\.pciconcursos\.com\.br", re.IGNORECASE),
    re.compile(r"oncursos\.com\.br", re.IGNORECASE),
    re.compile(r"^\s*www\.pcico\b", re.IGNORECASE),
    re.compile(r"^\s*Caderno\s+de\s+Prova\b", re.IGNORECASE),
    re.compile(r"^\s*Caderno\s+de\s+Prov\b", re.IGNORECASE),
    re.compile(r"\bTipo\s+\d{3}\b", re.IGNORECASE),
    re.compile(r"^\s*[A-Z]{2,10}-Prova\b", re.IGNORECASE),
    re.compile(r"^\s*[_=]{10,}\s*$"),
    re.compile(r"^\s*\d{1,2}\s*$"),
    re.compile(r"^\s*[A-Za-z0-9+/=]{30,}\s*$"),
]

# Subconjunto de ruídos que indicam troca forte de bloco/página.
HARD_BREAK_NOISE_RES = [
    re.compile(r"^\s*pcimarkpci\b", re.IGNORECASE),
    re.compile(r"www\.pciconcursos\.com\.br", re.IGNORECASE),
    re.compile(r"oncursos\.com\.br", re.IGNORECASE),
    re.compile(r"^\s*www\.pcico\b", re.IGNORECASE),
    re.compile(r"^\s*Caderno\s+de\s+Prova\b", re.IGNORECASE),
    re.compile(r"^\s*Caderno\s+de\s+Prov\b", re.IGNORECASE),
    re.compile(r"\bTipo\s+\d{3}\b", re.IGNORECASE),
    re.compile(r"^\s*[A-Z]{2,10}-Prova\b", re.IGNORECASE),
    re.compile(r"^\s*[A-Za-z0-9+/=]{30,}\s*$"),
]

# Marcadores que indicam transição de seção/prova; se aparecerem enquanto já
# estamos parseando alternativas, o bloco da questão atual deve ser encerrado.
STOP_LINE_RES = [
    re.compile(r"^\s*Aten[cç][aã]o\s*:", re.IGNORECASE),
    re.compile(r"^\s*Instru[cç][oõ]es\s*:", re.IGNORECASE),
    re.compile(r"^\s*As\s+quest[oõ]es\s+de\s+n[úu]meros\b", re.IGNORECASE),
    re.compile(r"^\s*DISCURSIVA\b", re.IGNORECASE),
    re.compile(r"^\s*REDA[CÇ][AÃ]O\b", re.IGNORECASE),
    re.compile(r"^\s*CONHECIMENTOS\b", re.IGNORECASE),
]

STOP_INLINE_RES = [
    re.compile(r"\bAten[cç][aã]o\s*:", re.IGNORECASE),
    re.compile(r"\bInstru[cç][oõ]es\s*:", re.IGNORECASE),
    re.compile(r"\bDISCURSIVA\b", re.IGNORECASE),
    re.compile(r"\bREDA[CÇ][AÃ]O\b", re.IGNORECASE),
    re.compile(r"\bCaderno\s+de\s+Prov", re.IGNORECASE),
    re.compile(r"pcimarkpci", re.IGNORECASE),
    re.compile(r"www\.pcico", re.IGNORECASE),
]


# ─── Parsing ─────────────────────────────────────────────────────────────────


def _detect_kind(text: str, alternatives: list) -> str:
    """Classifica o tipo da questão com base no enunciado e nas alternativas."""
    t = text.lower()
    has_roman = bool(re.search(r"\b(i{1,3}|iv|v{1,3}|vi{1,3}|ix|x)\b", t))
    if has_roman and ("correto" in t or "correta" in t or "afirmativa" in t):
        return "assertion_reason"
    if "verdadeiro" in t and "falso" in t:
        return "true_false"
    if not alternatives:
        return "discursive"
    return "multiple_choice"


def _confidence(n_alternatives: int) -> float:
    """Score de confiança baseado no número de alternativas detectadas."""
    if n_alternatives == 5:
        return 0.97
    if n_alternatives >= 3:
        return 0.85
    if n_alternatives >= 1:
        return 0.70
    return 0.50


def parse_gabarito(text: str) -> dict[int, str]:
    """
    Extrai o mapa de gabarito do texto bruto.
    Retorna {1: "a", 2: "c", ...}  (chave int evita ambiguidade de zero-padding)
    """
    return {
        int(m.group(1)): m.group(2).lower()
        for m in GABARITO_RE.finditer(text)
    }


def _is_noise_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    return any(rx.search(s) for rx in NOISE_LINE_RES)


def _is_hard_break_noise(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    return any(rx.search(s) for rx in HARD_BREAK_NOISE_RES)


def _append_wrapped(base: str, fragment: str) -> str:
    """Concatena fragmentos preservando hifenização de quebra de linha."""
    frag = fragment.strip()
    if not frag:
        return base
    if not base:
        return frag
    if base.endswith("-"):
        return base[:-1] + frag
    return f"{base} {frag}"


def _normalize_field_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _is_stop_line(line: str) -> bool:
    s = line.strip()
    return any(rx.search(s) for rx in STOP_LINE_RES)


def _inline_marker_label(match: re.Match) -> str:
    return (match.group(1) or match.group(2) or "").lower()


def _trim_alt_leak(text: str) -> str:
    """Corta vazamento de cabeçalhos/seções dentro do texto da alternativa."""
    if not text:
        return text

    cut_positions = []
    for rx in STOP_INLINE_RES:
        m = rx.search(text)
        if m:
            cut_positions.append(m.start())

    # Possível início de próxima questão dentro da alternativa.
    m_q = re.search(r"(?<![A-Za-z0-9])(\d{1,3})\s*[-.)]\s+", text)
    if m_q:
        cut_positions.append(m_q.start())

    if cut_positions:
        text = text[: min(cut_positions)].strip()

    # Remove número de página residual no fim (ex: "9,12 10").
    text = re.sub(r"\s+\d{1,2}\s*$", "", text).strip()
    return text


def _likely_cross_page_leak(
    line: str,
    seen_labels: set[str],
    current_alt_text: str,
) -> bool:
    """
    Heurísticas para interromper vazamento de texto para alternativa E.

    Cenário típico: após (E) 9,12 vem número de página + cabeçalho + texto da
    questão seguinte, sem boundary detectável no meio.
    """
    if seen_labels != {"a", "b", "c", "d", "e"}:
        return False

    s = line.strip()
    if not s:
        return False

    # Depois de completar A-E, uma linha puramente numérica indica virada.
    if s.isdigit():
        return True

    # Alternativa curta (geralmente numérica) não deve absorver parágrafos longos.
    if len(_normalize_field_text(current_alt_text)) <= 12 and len(s) >= 20:
        return True

    # Se a alternativa já está encerrada por pontuação forte e surge uma linha
    # com cara de novo bloco editorial, interrompe.
    if re.search(r"[.;!?]$", _normalize_field_text(current_alt_text)):
        if re.match(r"^[A-ZÁÀÂÃÉÊÍÓÔÕÚÇ]", s):
            return True

    return False


def _parse_question_block(block: str) -> tuple[str, list[dict]]:
    """
    Extrai enunciado + alternativas de um bloco entre dois boundaries.

    Implementação híbrida:
      1) Limpa ruído linha-a-linha e interrompe ao detectar mudança de seção.
      2) Junta o bloco em linha corrida preservando hifenização.
      3) Segmenta alternativas por regex inline, cobrindo casos com múltiplas
         alternativas na mesma linha.
    """
    cleaned = ""
    in_alternatives = False

    for raw_line in block.splitlines():
        line = raw_line.strip()
        if _is_noise_line(line):
            if in_alternatives and _is_hard_break_noise(line):
                break
            continue

        if in_alternatives and _is_stop_line(line):
            break

        cleaned = _append_wrapped(cleaned, line)

        if ALTERNATIVE_INLINE_RE.search(line):
            in_alternatives = True

    cleaned = _normalize_field_text(cleaned)
    if not cleaned:
        return "", []

    markers = list(ALTERNATIVE_INLINE_RE.finditer(cleaned))
    if not markers:
        return cleaned, []

    enunciado = _normalize_field_text(cleaned[: markers[0].start()])

    alternatives: list[dict] = []
    seen_labels: set[str] = set()
    for i, m in enumerate(markers):
        label = _inline_marker_label(m)
        if not label:
            continue
        if label in seen_labels:
            break

        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(cleaned)
        alt_text = _normalize_field_text(cleaned[start:end])
        alt_text = _trim_alt_leak(alt_text)
        if not alt_text:
            continue

        alternatives.append({"label": label, "text": alt_text})
        seen_labels.add(label)

    return enunciado, alternatives


def _truncate_repeated_labels(alternatives: list[dict]) -> list[dict]:
    """
    Remove alternativas a partir da primeira repetição de label.
    Corrige o artefato de layout 2-colunas onde alternativas de duas questões
    adjacentes são concatenadas (ex: a,b,c,d,e,a,b → a,b,c,d,e).
    """
    seen: set[str] = set()
    clean: list[dict] = []
    for a in alternatives:
        if a["label"] in seen:
            break
        seen.add(a["label"])
        clean.append(a)
    return clean


def parse_questions(
    text: str,
    gabarito: dict[int, str],
) -> tuple[list[dict], list[str]]:
    """
    Detecta boundaries de questões e extrai cada uma.

    Retorna:
      - lista de dicts com os dados de cada questão
      - lista de avisos (questão sem gabarito, alternativas ausentes, etc.)

    Proteções contra artefatos de extração:
      - Deduplicação por número: se o mesmo número de questão aparece mais de uma
        vez no texto (ex: parágrafo numerado em texto-base LP + questão real),
        mantém a versão com mais alternativas.
      - Truncagem de labels repetidos: corrige merge de 2 questões em 1 bloco.
    """
    raw: list[dict] = []
    warnings:  list[str]  = []

    raw_boundaries = list(QUESTION_BOUNDARY.finditer(text))

    boundaries = []
    for m in raw_boundaries:
        num = int(m.group(1))

        if num < 1 or num > MAX_REASONABLE_QNUM:
            continue

        boundaries.append(m)

    if not boundaries:
        return [], ["Nenhum boundary de questão detectado no texto"]

    for i, match in enumerate(boundaries):
        num   = int(match.group(1))
        start = match.end()
        end   = boundaries[i + 1].start() if i + 1 < len(boundaries) else len(text)
        block = text[start:end].strip()

        enunciado, alternatives = _parse_question_block(block)
        alternatives = _truncate_repeated_labels(alternatives)

        answer = gabarito.get(num)
        if not answer:
            warnings.append(f"Q{num:02d}: sem gabarito")

        raw.append({
            "number":       num,
            "text":         enunciado,
            "alternatives": alternatives,
            "question_kind": _detect_kind(enunciado, alternatives),
            "answer_key": {
                "official":      answer,
                "revised":       None,
                "revision_note": None,
            },
            "extraction_confidence": _confidence(len(alternatives)),
            "context_window": {
                "raw_text_before": text[max(0, match.start() - 200) : match.start()],
                "raw_text_after":  text[end : end + 200],
            },
        })

    # Deduplicação por número: mantém a versão com mais alternativas.
    # Resolve o caso de PDFs com texto-base numerado (ex: "1. A bela cidade...")
    # que precede as questões reais com o mesmo número.
    best: dict[int, dict] = {}
    for q in raw:
        n = q["number"]
        if n not in best:
            best[n] = q
            continue

        old = best[n]
        old_key = (len(old["alternatives"]), len(old["text"]))
        new_key = (len(q["alternatives"]), len(q["text"]))
        if new_key > old_key:
            best[n] = q

    questions = sorted(best.values(), key=lambda x: x["number"])

    deduped = len(raw) - len(questions)
    if deduped:
        warnings.append(f"{deduped} boundary(s) duplicado(s) descartado(s) por deduplicação")

    return questions, warnings


# ─── Processamento de um exam ────────────────────────────────────────────────


def _extract_exam(exam_doc: dict, db) -> None:
    exam_id = exam_doc["_id"]
    folder  = Path(exam_doc["files"]["prova"]["path"]).parent
    now     = datetime.now(timezone.utc)

    try:
        # Extração de texto nativo
        prova_data = extract_native_text(folder / "prova.pdf")
        gab_data   = extract_native_text(folder / "gabarito.pdf")

        # Persiste artefatos brutos no disco (para reprocessamento e debug)
        prova_raw_path = save_raw_artifact(
            folder, "prova", {**prova_data, "exam_folder": str(folder)}
        )
        gab_raw_path = save_raw_artifact(
            folder, "gabarito", {**gab_data, "exam_folder": str(folder)}
        )

        # PDF escaneado: marca e interrompe (OCR é Fase V2)
        if prova_data["needs_ocr"]:
            db.exams.update_one(
                {"_id": exam_id},
                {"$set": {
                    "extraction.status":    "needs_ocr",
                    "extraction.needs_ocr": True,
                    "updated_at":           now,
                }},
            )
            print(
                f"  [OCR] {folder.name} "
                f"— texto insuficiente ({prova_data['char_count']} chars)"
            )
            return

        # Parsing
        gabarito = parse_gabarito(full_text(gab_data))
        questions, warnings = parse_questions(full_text(prova_data), gabarito)

        # exam_summary: snapshot desnormalizado para evitar $lookup em hot paths
        exam_summary = {
            "orgao":      exam_doc["orgao"],
            "orgao_slug": exam_doc["orgao_slug"],
            "ano":        exam_doc["ano"],
            "peso":       exam_doc["peso"],
            "banca":      exam_doc["banca"],
            "cargo_slug": exam_doc["cargo_slug"],
        }

        # Monta documentos de questões
        q_docs = [
            {
                "schema_version": 1,

                "exam_id":      exam_id,
                "exam_summary": exam_summary,

                "source_type":   "original",
                "question_kind": q["question_kind"],
                "number":        q["number"],

                "text":         q["text"],
                "alternatives": q["alternatives"],
                "answer_key":   q["answer_key"],

                "taxonomy": {
                    "disciplina":    None,
                    "assunto":       None,
                    "subtopico":     None,
                    "topico_edital": None,
                    "topic_id":      None,
                },

                "editorial_similarity_fcc": None,
                "extraction_confidence":    q["extraction_confidence"],

                "review_status": "pending",
                "quality_score": None,

                "flags": {
                    "is_ambiguous":  False,
                    "is_outdated":   False,
                    "has_image":     False,
                    "has_table":     False,
                    "needs_context": False,
                    "ocr_extracted": False,
                },

                "context_window":      q["context_window"],
                "generation_run_id":   None,
                "linked_question_ids": [],
                "embedding":           None,

                "created_at": now,
                "updated_at": now,
            }
            for q in questions
        ]

        # Insere questões com ordered=False para tolerar duplicatas
        # (o índice unique em exam_id+number evita re-inserção em reprocessamento)
        # Para reprocessamento confiável, removemos as questões originais da prova
        # antes de inserir o novo resultado parseado.
        db.questions.delete_many({"exam_id": exam_id, "source_type": "original"})

        inserted_count = 0
        if q_docs:
            try:
                result = db.questions.insert_many(q_docs, ordered=False)
                inserted_count = len(result.inserted_ids)
            except BulkWriteError as bwe:
                inserted_count = bwe.details.get("nInserted", 0)
                dup = sum(
                    1
                    for e in bwe.details.get("writeErrors", [])
                    if e.get("code") == 11000
                )
                if dup:
                    warnings.append(f"{dup} questão(ões) duplicada(s) ignorada(s)")

        # Atualiza o exam com resultado completo da extração
        db.exams.update_one(
            {"_id": exam_id},
            {"$set": {
                "extraction.status":                  "completed",
                "extraction.method":                  "native_text",
                "extraction.needs_ocr":               False,
                "extraction.tool":                    prova_data["tool"],
                "extraction.tool_version":            prova_data["tool_version"],
                "extraction.extracted_at":            now,
                "extraction.question_count_detected": len(q_docs),
                "extraction.parse_warnings":          warnings,

                "raw_text_artifacts.prova": {
                    "path":         str(prova_raw_path),
                    "method":       prova_data["method"],
                    "tool":         prova_data["tool"],
                    "tool_version": prova_data["tool_version"],
                    "page_count":   len(prova_data["pages"]),
                    "char_count":   prova_data["char_count"],
                    "extracted_at": now,
                },
                "raw_text_artifacts.gabarito": {
                    "path":         str(gab_raw_path),
                    "method":       gab_data["method"],
                    "tool":         gab_data["tool"],
                    "tool_version": gab_data["tool_version"],
                    "page_count":   len(gab_data["pages"]),
                    "char_count":   gab_data["char_count"],
                    "extracted_at": now,
                },

                "stats.question_count": inserted_count,
                "updated_at":           now,
            }},
        )

        warn_str = f" | {len(warnings)} aviso(s)" if warnings else ""
        print(f"  [OK] {folder.name} → {inserted_count} questão(ões){warn_str}")
        if warnings:
            for w in warnings:
                print(f"       ⚠ {w}")

    except Exception as exc:
        db.exams.update_one(
            {"_id": exam_id},
            {"$set": {
                "extraction.status": "error",
                "extraction.error":  str(exc),
                "updated_at":        now,
            }},
        )
        print(f"  [ERRO] {folder.name}: {exc}")


# ─── Entry point ─────────────────────────────────────────────────────────────


def run() -> None:
    db    = get_db()
    exams = list(db.exams.find(
        {"extraction.status": "pending"},
        {"embedding": 0},  # campo não existe ainda, mas boa prática preventiva
    ))
    print(f"[Fase 2] {len(exams)} prova(s) com status 'pending'")

    for exam in exams:
        _extract_exam(exam, db)

    needs_ocr = db.exams.count_documents({"extraction.status": "needs_ocr"})
    errors    = db.exams.count_documents({"extraction.status": "error"})
    completed = db.exams.count_documents({"extraction.status": "completed"})

    print(
        f"\n[Fase 2] Concluído — "
        f"completas: {completed} | needs_ocr: {needs_ocr} | erros: {errors}"
    )
