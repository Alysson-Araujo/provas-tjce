"""
Fase 1 — Ingestão do acervo físico → coleção exams

Para cada pasta em provas_fcc/**/  que contenha metadata.json:
  1. Lê metadata.json (gerado pelo downloader)
  2. Calcula SHA256 de prova.pdf e gabarito.pdf
  3. Verifica idempotência pelo SHA256 (pula se já existir)
  4. Insere documento em exams com extraction.status = "pending"
"""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from db.client import get_db
from utils.slugify import slugify

ROOT_DIR = Path(os.environ.get("ROOT_DIR", "provas_fcc"))


# ─── Helpers ─────────────────────────────────────────────────────────────────


def _sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_entry(path: Path) -> dict:
    exists = path.exists()
    return {
        "path":       str(path),
        "uri":        None,
        "size_bytes": path.stat().st_size if exists else None,
        "sha256":     _sha256(path),
        "mime_type":  "application/pdf",
    }


def _parse_peso(folder: Path) -> int:
    """Extrai o peso do nome da pasta pai: peso_3 → 3."""
    try:
        return int(folder.parent.name.split("_")[1])
    except (IndexError, ValueError):
        return 0


# ─── Entry point ─────────────────────────────────────────────────────────────


def run() -> None:
    db = get_db()
    now = datetime.now(timezone.utc)
    inserted = skipped = errors = 0

    meta_paths = sorted(ROOT_DIR.rglob("metadata.json"))
    print(f"[Fase 1] {len(meta_paths)} metadata.json encontrados em {ROOT_DIR}")

    for meta_path in meta_paths:
        folder = meta_path.parent

        try:
            with meta_path.open(encoding="utf-8") as f:
                meta = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"  [ERRO] Leitura de {meta_path}: {e}")
            errors += 1
            continue

        prova_path    = folder / "prova.pdf"
        gabarito_path = folder / "gabarito.pdf"
        prova_entry   = _file_entry(prova_path)
        gab_entry     = _file_entry(gabarito_path)

        # Idempotência: pula se já existe um exam com o mesmo SHA256
        if prova_entry["sha256"] and db.exams.find_one(
            {"files.prova.sha256": prova_entry["sha256"]}
        ):
            print(f"  [SKIP] {folder.name}")
            skipped += 1
            continue

        orgao = meta.get("orgao_catalogo", "")
        cargo = meta.get("cargo_catalogo", "")
        peso  = _parse_peso(folder)

        doc = {
            "schema_version": 1,

            "banca":      meta.get("banca", "FCC"),
            "orgao":      orgao,
            "orgao_slug": slugify(orgao),
            "ano":        meta.get("ano"),
            "cargo":      cargo,
            "cargo_slug": slugify(cargo)[:80],
            "peso":       peso,

            "files": {
                "prova":    prova_entry,
                "gabarito": gab_entry,
            },

            # Preenchido pela Fase 2
            "raw_text_artifacts": {
                "prova":    None,
                "gabarito": None,
            },

            "extraction": {
                "status":                  "pending",
                "method":                  None,
                "needs_ocr":               False,
                "ocr_tool":                None,
                "tool":                    None,
                "tool_version":            None,
                "extracted_at":            None,
                "question_count_detected": None,
                "parse_warnings":          [],
                "error":                   None,
            },

            "source": {
                "catalog_entry": {
                    "cargo_original": cargo,
                    "orgao_original": orgao,
                },
                "pci_match": meta.get("match_pci"),
            },

            "stats": {
                "question_count":           0,
                "questions_with_embedding": 0,
                "questions_reviewed":       0,
                "questions_approved":       0,
                "questions_needs_ocr":      0,
            },

            "created_at": now,
            "updated_at": now,
        }

        try:
            result = db.exams.insert_one(doc)
            print(f"  [INSERT] {folder.name} → {result.inserted_id}")
            inserted += 1
        except Exception as e:
            print(f"  [ERRO] insert {folder.name}: {e}")
            errors += 1

    print(
        f"\n[Fase 1] Concluído — "
        f"inseridos: {inserted} | pulados: {skipped} | erros: {errors}"
    )
