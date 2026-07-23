#!/usr/bin/env python3
"""
run_etl.py — Orquestrador do pipeline ETL FCC/TJCE → MongoDB

Uso:
    python run_etl.py --phase 0          # cria/atualiza índices
    python run_etl.py --phase 1          # ingere provas do disco
    python run_etl.py --phase 2          # extrai questões dos PDFs
    python run_etl.py --phase 5          # atualiza stats derivadas
    python run_etl.py --phase 6          # seed de tópicos do edital
    python run_etl.py --phase 7          # gera questões novas (Gemini)
    python run_etl.py --phase 0,1,2,5,6 # executa ETL base (recomendado)

Fases disponíveis:
    0 — Criação/atualização de índices MongoDB
    1 — Ingestão: lê metadata.json das pastas e insere em exams
    2 — Extração: extrai questões dos PDFs e insere em questions
    3 — Classificação por tópico
    4 — Geração de embeddings (V2 — não implementada)
    5 — Atualização de stats derivadas em exams
    6 — Seed de tópicos do edital (TJCE_2026_F06)
    7 — Geração de questões novas (Gemini, source_type=generated)

Requer:
    .env com MONGO_URI, DB_NAME e ROOT_DIR
    pip install pymongo pdfplumber python-dotenv
"""

import argparse
import sys

from dotenv import load_dotenv

load_dotenv()

from db.client import get_db
from db.indexes import create_all_indexes
from etl import (
    phase1_ingest,
    phase2_extract,
    phase3_classify,
    phase4_embed,
    phase5_stats,
    phase7_generate,
    seed_topics,
)

DIVIDER = "─" * 55

PHASES = {
    0: ("Criação de índices",        lambda db: create_all_indexes(db)),
    1: ("Ingestão de provas",        lambda db: phase1_ingest.run()),
    2: ("Extração de questões",      lambda db: phase2_extract.run()),
    3: ("Classificação por tópico",  lambda db: phase3_classify.run()),
    4: ("Geração de embeddings",     lambda db: phase4_embed.run()),
    5: ("Atualização de stats",      lambda db: phase5_stats.run()),
    6: ("Seed de tópicos (edital)",  lambda db: seed_topics.run()),
    7: ("Geração de questões (Gemini)", lambda db: phase7_generate.run()),
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pipeline ETL FCC/TJCE → MongoDB",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exemplos:\n"
            "  python run_etl.py --phase 0,1,2    # setup + ingestão + extração\n"
            "  python run_etl.py --phase 2        # só reprocessa pendentes\n"
            "  python run_etl.py --phase 5        # só atualiza stats\n"
        ),
    )
    parser.add_argument(
        "--phase",
        default="0,1,2",
        metavar="N[,N...]",
        help="Fases a executar, separadas por vírgula (padrão: 0,1,2)",
    )
    args = parser.parse_args()

    try:
        phases = [int(p.strip()) for p in args.phase.split(",")]
    except ValueError:
        print("[ERRO] --phase aceita apenas números separados por vírgula (ex: 0,1,2).")
        sys.exit(1)

    unknown = [p for p in phases if p not in PHASES]
    if unknown:
        print(f"[ERRO] Fase(s) desconhecida(s): {unknown}. Disponíveis: {sorted(PHASES)}")
        sys.exit(1)

    db = get_db()

    for phase in phases:
        label, handler = PHASES[phase]
        print(f"\n{DIVIDER}")
        print(f"  Fase {phase}: {label}")
        print(DIVIDER)
        handler(db)

    print(f"\n{DIVIDER}")
    print("  Pipeline concluído.")
    print(DIVIDER)


if __name__ == "__main__":
    main()
