#!/usr/bin/env python3
"""
downloader_provas_fcc.py
========================
Baixa provas FCC de TI do PCI Concursos e organiza assim:

provas_fcc/
  peso_3/
    2016_trt_23a_analista_judiciario_ti/
      prova.pdf
      gabarito.pdf
      metadata.json
  peso_2/
    ...

Pré-requisitos:
    pip install requests beautifulsoup4

Uso:
    python downloader_provas_fcc.py

Observações:
- O script lê um catálogo CSV com prova, órgão, ano e peso.
- Faz scraping das páginas do PCI Concursos para localizar a página da prova.
- Na página da prova, tenta localizar links separados de prova e gabarito.
- Se não conseguir baixar algum arquivo, salva review_links.txt dentro da pasta.
- Mantém cache: se a pasta já existir com prova.pdf/gabarito.pdf, ele pula.
"""

import csv
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.pciconcursos.com.br"
SEARCH_PAGES = [
    BASE_URL + "/provas/tecnologia-da-informacao-fcc",
    BASE_URL + "/provas/analista-judiciario-tecnologia-da-informacao",
]

CATALOG_FILE = "catalogo_provas_fcc.csv"
ROOT_DIR = Path("provas_fcc")
LOG_FILE = Path("download_log.txt")
DELAY = 2.0

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Referer": BASE_URL,
}


def slugify(text: str) -> str:
    text = text.lower().strip()
    mapa = {
        "á": "a", "à": "a", "ã": "a", "â": "a", "ä": "a",
        "é": "e", "è": "e", "ê": "e", "ë": "e",
        "í": "i", "ì": "i", "î": "i", "ï": "i",
        "ó": "o", "ò": "o", "õ": "o", "ô": "o", "ö": "o",
        "ú": "u", "ù": "u", "û": "u", "ü": "u",
        "ç": "c",
        "ª": "a", "º": "o",
    }
    for k, v in mapa.items():
        text = text.replace(k, v)
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")


def log(msg: str):
    print(msg)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(msg + "\n")


def make_prova_dir(peso: int, ano: int, orgao: str, cargo: str) -> Path:
    folder_name = f"{ano}_{slugify(orgao)}_{slugify(cargo)[:70]}"
    path = ROOT_DIR / f"peso_{peso}" / folder_name
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_catalog():
    items = []
    with open(CATALOG_FILE, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            items.append({
                "cargo": row["cargo"].strip(),
                "ano": int(row["ano"]),
                "orgao": row["orgao"].strip(),
                "banca": row.get("banca", "FCC").strip() or "FCC",
                "peso": int(row["peso"]),
            })
    return items


def collect_pci_index(session: requests.Session):
    index = {}
    all_rows = []
    for page in SEARCH_PAGES:
        log(f"[SCAN] {page}")
        r = session.get(page, headers=HEADERS, timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        for tr in soup.select("table tr"):
            tds = tr.find_all("td")
            if len(tds) < 3:
                continue
            a = tds[0].find("a", href=True)
            if not a:
                continue

            cargo = a.get_text(" ", strip=True)
            href = a["href"]

            try:
                ano = int(tds[1].get_text(strip=True))
            except Exception:
                continue

            orgao = tds[2].get_text(" ", strip=True)
            full = urljoin(BASE_URL, href)

            row = {
                "cargo": cargo,
                "ano": ano,
                "orgao": orgao,
                "page_url": full,
            }
            all_rows.append(row)
            index[(slugify(cargo), ano, slugify(orgao))] = row

        time.sleep(DELAY)
    return index, all_rows


def fuzzy_match(target, all_rows):
    cargo_t = slugify(target["cargo"])
    orgao_t = slugify(target["orgao"])
    ano_t = target["ano"]

    # 1. match exato por chave já foi tentado antes
    # 2. match por ano + órgão + tecnologia/info/sistemas no cargo
    for row in all_rows:
        cargo_r = slugify(row["cargo"])
        orgao_r = slugify(row["orgao"])
        if row["ano"] == ano_t and orgao_r == orgao_t:
            if any(k in cargo_r for k in ["tecnologia", "informacao", "sistemas", "analista_judiciario"]):
                return row

    # 3. match por órgão + cargo parecido
    for row in all_rows:
        cargo_r = slugify(row["cargo"])
        orgao_r = slugify(row["orgao"])
        if row["ano"] == ano_t and orgao_r == orgao_t:
            common = sum(1 for part in cargo_t.split("_") if part and part in cargo_r)
            if common >= 2:
                return row

    return None


def extract_file_links(page_url: str, session: requests.Session):
    """
    Extrai URLs de prova e gabarito da página do PCI Concursos.

    Estratégia de prioridade (menor número = melhor):
      P0 – link termina em .pdf E está num subpath /provas/{id}/ (URL com hash)
      P1 – link termina em .pdf em outro caminho
      P2 – link /provas/download/... sem .pdf explícito
      P3 – derived: nome de PDF encontrado no texto da página

    O link de navegação "/provas/" é explicitamente ignorado.
    """
    r = session.get(page_url, headers={**HEADERS, "Referer": BASE_URL}, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    all_candidates = []
    prova_picks: list[tuple[int, str]] = []
    gabarito_picks: list[tuple[int, str]] = []

    # URL raiz da seção provas – precisa ser ignorada explicitamente
    provas_root = (BASE_URL + "/provas/").lower()

    for a in soup.find_all("a", href=True):
        raw_href = a["href"]
        if raw_href.startswith("javascript:"):
            continue
        href = urljoin(page_url, raw_href)
        text = a.get_text(" ", strip=True).lower()
        href_l = href.lower()
        filename = href_l.rsplit("/", 1)[-1]  # parte final da URL

        all_candidates.append({"text": text, "href": href})

        # Ignora o link de navegação "/provas/" (causa do bug)
        if href_l.rstrip("/") == provas_root.rstrip("/"):
            continue

        is_pdf_link = href_l.endswith(".pdf")
        # URL com hash numérico: /provas/{id}/{hash}/arquivo.pdf
        is_hashed_pdf = bool(re.search(r"/provas/\d+/[0-9a-f]+/", href_l)) and is_pdf_link
        is_download_path = "/provas/download/" in href_l

        # Relevante apenas se for PDF, path com hash ou link de download
        if not (is_pdf_link or is_hashed_pdf or is_download_path):
            continue

        is_gabarit = "gabarit" in text or "gabarit" in filename
        # "prova" restrito: no texto de ação (ver/baixar) OU no nome do arquivo
        is_prova = (
            ("ver prova" in text or "baixar prova" in text)
            or ("prova" in filename and not is_gabarit)
        )

        if is_gabarit:
            priority = 0 if is_hashed_pdf else (1 if is_pdf_link else 2)
            gabarito_picks.append((priority, href))
        elif is_prova:
            priority = 0 if is_hashed_pdf else (1 if is_pdf_link else 2)
            prova_picks.append((priority, href))

    # Derived: PDFs mencionados no texto visível da página
    text_blob = soup.get_text("\n", strip=True)
    for name in re.findall(r'(?:ver|baixar)\s+([\w\-.]+\.pdf)', text_blob, flags=re.I):
        low = name.lower()
        direct = page_url.rstrip("/") + "/" + name
        all_candidates.append({"text": f"derived:{name}", "href": direct})
        if "gabarit" in low:
            gabarito_picks.append((3, direct))
        else:
            prova_picks.append((3, direct))

    # Melhor candidato = menor prioridade
    prova_url = min(prova_picks, key=lambda x: x[0])[1] if prova_picks else None
    gabarito_url = min(gabarito_picks, key=lambda x: x[0])[1] if gabarito_picks else None

    # Lista ordenada de todos os PDFs para fallback (sem duplicatas)
    seen: set[str] = set()
    pdf_fallback: list[str] = []
    for _, url in sorted(prova_picks + gabarito_picks, key=lambda x: x[0]):
        if url not in seen:
            seen.add(url)
            pdf_fallback.append(url)

    return {
        "prova_url": prova_url,
        "gabarito_url": gabarito_url,
        "candidates": all_candidates,
        "pdf_fallback": pdf_fallback,
    }


def try_download(url: str, dest: Path, session: requests.Session, referer: str) -> bool:
    """
    Tenta baixar `url` para `dest`.
    - Escreve num .tmp antes de validar (evita arquivo corrompido no destino)
    - Valida assinatura %PDF- nos primeiros bytes
    - Retorna True apenas se o PDF foi salvo com sucesso
    """
    try:
        headers = {**HEADERS, "Referer": referer}
        r = session.get(url, headers=headers, timeout=60, stream=True, allow_redirects=True)
        if r.status_code != 200:
            log(f"      HTTP {r.status_code}: {url}")
            return False
        ctype = r.headers.get("content-type", "").lower()
        if "html" in ctype:
            log(f"      content-type html (bloqueio?): {url}")
            return False

        tmp = dest.with_suffix(".tmp")
        with tmp.open("wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        with tmp.open("rb") as fh:
            magic = fh.read(5)

        if magic == b"%PDF-":
            tmp.rename(dest)
            return True

        log(f"      não é PDF (magic={magic!r}): {url}")
        tmp.unlink(missing_ok=True)
        return False
    except Exception as exc:
        log(f"      exceção ao baixar {url}: {exc}")
        return False


def download_with_fallback(
    primary_url: str | None,
    pdf_fallback: list[str],
    dest: Path,
    session: requests.Session,
    page_url: str,
) -> bool:
    """
    Tenta primary_url primeiro.
    Se falhar, percorre pdf_fallback em ordem de prioridade.
    Salva o primeiro que começar com %PDF-.
    """
    tried: set[str] = set()
    queue = []
    if primary_url:
        queue.append(primary_url)
    for u in pdf_fallback:
        if u not in queue:
            queue.append(u)

    for url in queue:
        if url in tried:
            continue
        tried.add(url)
        log(f"      tentando: {url}")
        if try_download(url, dest, session, referer=page_url):
            return True
    return False


def write_metadata(folder: Path, item: dict, match: dict | None, links: dict | None):
    payload = {
        "cargo_catalogo": item["cargo"],
        "ano": item["ano"],
        "orgao_catalogo": item["orgao"],
        "banca": item["banca"],
        "peso": item["peso"],
        "match_pci": match,
        "links_extraidos": {
            "prova_url": links.get("prova_url") if links else None,
            "gabarito_url": links.get("gabarito_url") if links else None,
        },
        "arquivos_esperados": {
            "prova": "prova.pdf",
            "gabarito": "gabarito.pdf",
        }
    }
    with (folder / "metadata.json").open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def write_review(folder: Path, item: dict, match: dict | None, links: dict | None):
    with (folder / "review_links.txt").open("w", encoding="utf-8") as f:
        f.write("CATÁLOGO\n")
        f.write(json.dumps(item, ensure_ascii=False, indent=2))
        f.write("\n\nMATCH PCI\n")
        f.write(json.dumps(match, ensure_ascii=False, indent=2) if match else "None")
        f.write("\n\nLINKS EXTRAÍDOS\n")
        f.write(json.dumps(links, ensure_ascii=False, indent=2) if links else "None")


def already_done(folder: Path):
    prova = (folder / "prova.pdf").exists()
    gabarito = (folder / "gabarito.pdf").exists()
    return prova and gabarito


def main():
    ROOT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("", encoding="utf-8")

    session = requests.Session()
    session.headers.update(HEADERS)

    catalog = load_catalog()
    log(f"Catálogo carregado: {len(catalog)} provas")

    pci_index, all_rows = collect_pci_index(session)
    log(f"Entradas coletadas do PCI: {len(all_rows)}")

    ok_total = 0
    review_total = 0

    for item in catalog:
        folder = make_prova_dir(item["peso"], item["ano"], item["orgao"], item["cargo"])

        if already_done(folder):
            log(f"[SKIP] Já possui prova e gabarito: {folder}")
            ok_total += 1
            continue

        exact = pci_index.get((slugify(item["cargo"]), item["ano"], slugify(item["orgao"])))
        match = exact or fuzzy_match(item, all_rows)

        if not match:
            log(f"[REVIEW] Match não encontrado: {item['ano']} | {item['orgao']} | {item['cargo']}")
            write_metadata(folder, item, None, None)
            write_review(folder, item, None, None)
            review_total += 1
            continue

        log(f"[MATCH] {item['ano']} | {item['orgao']} | {item['cargo']}")
        log(f"        PCI -> {match['orgao']} | {match['cargo']}")

        links = extract_file_links(match["page_url"], session)
        write_metadata(folder, item, match, links)

        baixou_prova = False
        baixou_gabarito = False

        prova_dest = folder / "prova.pdf"
        gabarito_dest = folder / "gabarito.pdf"

        pdf_fallback = links.get("pdf_fallback", [])

        if not prova_dest.exists():
            baixou_prova = download_with_fallback(
                links.get("prova_url"), pdf_fallback, prova_dest, session, match["page_url"]
            )
            log(f"   -> prova.pdf {'OK' if baixou_prova else 'falhou'}")

        if not gabarito_dest.exists():
            baixou_gabarito = download_with_fallback(
                links.get("gabarito_url"), pdf_fallback, gabarito_dest, session, match["page_url"]
            )
            log(f"   -> gabarito.pdf {'OK' if baixou_gabarito else 'falhou'}")

        if (prova_dest.exists() and gabarito_dest.exists()):
            ok_total += 1
        else:
            write_review(folder, item, match, links)
            review_total += 1

        time.sleep(DELAY)

    log("=" * 60)
    log(f"Concluído. Pastas completas: {ok_total}")
    log(f"Pastas para revisão: {review_total}")
    log(f"Saída em: {ROOT_DIR.resolve()}")
    log("=" * 60)


if __name__ == "__main__":
    main()
