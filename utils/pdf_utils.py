import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pdfplumber

# Limiar de caracteres: abaixo disso o PDF provavelmente está escaneado
MIN_CHARS_NATIVE = 200

# Limiar de chars de conteúdo (excluindo watermarks): abaixo disso, o PDF
# tem apenas cabeçalho/watermarks e o conteúdo real está em imagem
MIN_CONTENT_CHARS = 1500

# Padrão de watermark do pciconcursos.com.br
_PCIMARK_LINE = re.compile(r"pcimarkpci\s+\S+:\S+")
_PCISITE_LINE = re.compile(r"www\.pciconcursos\.com\.br")

# Regex para identificar tokens de número de questão (ex: "1.", "12)", "100.")
# Usado em extract_words() para detectar colunas
_QNUM_RE = re.compile(r"^\d{1,3}[.)]")

# A coluna direita começa nesta fração da largura da página
_SPLIT_RATIO = 0.47

# A coluna direita é detectada se o x0 do número exceder esta fração
_RIGHT_THRESHOLD_RATIO = 0.45


def _strip_watermarks(text: str) -> str:
    """Remove linhas de watermark do pciconcursos para detectar PDF imagem."""
    lines = text.splitlines()
    cleaned = [
        ln for ln in lines
        if not _PCIMARK_LINE.search(ln) and not _PCISITE_LINE.search(ln)
    ]
    return "\n".join(cleaned)


def extract_page_text(page) -> str:
    """
    Extrai texto de uma página com detecção automática de layout 2-colunas.

    Estratégia:
      - Conta números de questão (tokens que casam com \\d{1,3}[.)]) cujo
        x0 esteja além de 45% da largura da página.
      - Se ≥ 2 encontrados → layout 2-colunas: crop left + crop right.
      - Caso contrário → extract_text() padrão.

    O ponto de split em x = w * 0.47 funciona para ambos os subtipos:
      ARTICLE_LEFT   — artigo na esquerda, questões na direita
      BILATERAL      — questões nas duas colunas
    """
    w = page.width
    h = page.height
    threshold = w * _RIGHT_THRESHOLD_RATIO

    words = page.extract_words()
    right_qnum_count = sum(
        1 for word in words
        if word["x0"] > threshold and _QNUM_RE.match(word["text"])
    )

    if right_qnum_count >= 2:
        split = w * _SPLIT_RATIO
        left_text  = page.crop((0, 0, split, h)).extract_text() or ""
        right_text = page.crop((split, 0, w, h)).extract_text() or ""
        return left_text + "\n" + right_text
    else:
        return page.extract_text() or ""


def extract_native_text(pdf_path: Path) -> dict:
    pages: list[dict] = []
    total_chars = 0

    with pdfplumber.open(str(pdf_path)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = extract_page_text(page)
            pages.append({"page": i, "text": text})
            total_chars += len(text)

    # Detecta PDF imagem: total_chars baixo OU só conteúdo de watermark/cabeçalho
    content_chars = len(_strip_watermarks("\n".join(p["text"] for p in pages)).strip())
    needs_ocr = total_chars < MIN_CHARS_NATIVE or content_chars < MIN_CONTENT_CHARS

    return {
        "method":        "native_text",
        "tool":          "pdfplumber",
        "tool_version":  pdfplumber.__version__,
        "extracted_at":  datetime.now(timezone.utc).isoformat(),
        "char_count":    total_chars,
        "content_chars": content_chars,
        "needs_ocr":     needs_ocr,
        "pages":         pages,
    }


def save_raw_artifact(folder: Path, name: str, data: dict) -> Path:
    raw_dir = folder / "raw_text"
    raw_dir.mkdir(exist_ok=True)
    dest = raw_dir / f"{name}_raw.json"
    dest.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return dest


def full_text(raw_artifact: dict) -> str:
    return "\n".join(p["text"] for p in raw_artifact.get("pages", []))
