#!/usr/bin/env python3
"""Render scanned PDFs and extract clean text/metadata with Gemini."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_DPI = 200
REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_BIN = Path(
    "/Users/paulprivate/.cache/codex-runtimes/"
    "codex-primary-runtime/dependencies/bin"
)


EXTRACTION_PROMPT = """You are extracting a scanned building-safety PDF page.
Return strict JSON only. Preserve readable text verbatim and keep the original
order where possible. Describe photos, drawings, stamps, forms, checkboxes, and
diagrams because they may matter for later natural-language search.

Required JSON shape:
{
  "ocr_text": "all readable text from the page, in reading order",
  "headings": ["visible section headings or title-like text"],
  "tables": [
    {
      "title": "short title or empty string",
      "headers": ["column heading"],
      "rows": [["cell text"]]
    }
  ],
  "figures": [
    {
      "kind": "photo|diagram|logo|stamp|signature|other",
      "description": "concise description of visual content and any readable labels"
    }
  ],
  "warnings": ["uncertainty, illegible regions, rotated text, cropped content"],
  "document_type_hints": ["fire risk assessment|FRAEW|EICR|inventory|other"],
  "topics": ["short searchable topics from this page"]
}
"""


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def find_binary(name: str, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    bundled = BUNDLED_BIN / name
    if bundled.exists():
        return str(bundled)
    return name


def run_command(args: list[str]) -> str:
    try:
        completed = subprocess.run(
            args,
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise SystemExit(f"Required command not found: {args[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() or exc.stdout.strip()
        raise RuntimeError(f"Command failed: {' '.join(args)}\n{detail}") from exc
    return completed.stdout


def pdf_page_count(pdfinfo_bin: str, pdf_path: Path) -> int:
    output = run_command([pdfinfo_bin, str(pdf_path)])
    match = re.search(r"^Pages:\s+(\d+)\s*$", output, flags=re.MULTILINE)
    if not match:
        raise RuntimeError(f"Could not determine page count for {pdf_path}")
    return int(match.group(1))


def slugify_pdf(path: Path) -> str:
    stem = path.stem.lower()
    stem = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")
    digest = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:8]
    return f"{stem[:70]}-{digest}"


def render_page(
    pdftoppm_bin: str,
    pdf_path: Path,
    page_number: int,
    output_png: Path,
    dpi: int,
) -> None:
    if output_png.exists():
        return
    output_png.parent.mkdir(parents=True, exist_ok=True)
    prefix = output_png.with_suffix("")
    run_command(
        [
            pdftoppm_bin,
            "-png",
            "-r",
            str(dpi),
            "-f",
            str(page_number),
            "-l",
            str(page_number),
            "-singlefile",
            str(pdf_path),
            str(prefix),
        ]
    )


def page_prompt(source_pdf: Path, page_number: int, page_count: int) -> str:
    return (
        EXTRACTION_PROMPT
        + f"\nSource PDF: {source_pdf.name}\n"
        + f"Page: {page_number} of {page_count}\n"
    )


def call_gemini(
    image_path: Path,
    prompt: str,
    api_key: str,
    model: str,
    timeout: int,
) -> dict[str, Any]:
    image_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": image_b64,
                        }
                    },
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
        },
    }
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + urllib.parse.quote(model, safe="")
        + ":generateContent?key="
        + urllib.parse.quote(api_key, safe="")
    )
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode("utf-8"))

    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini returned no candidates: {body}")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "\n".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise RuntimeError(f"Gemini returned no text: {body}")
    return parse_json_response(text)


def parse_json_response(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
        if not match:
            raise
        value = json.loads(match.group(1))
    if not isinstance(value, dict):
        raise ValueError("Gemini response must be a JSON object")
    return value


def empty_page_result(error: str | None = None) -> dict[str, Any]:
    warnings = [error] if error else []
    return {
        "ocr_text": "",
        "headings": [],
        "tables": [],
        "figures": [],
        "warnings": warnings,
        "document_type_hints": [],
        "topics": [],
    }


def normalize_page_result(page_number: int, raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "page_number": page_number,
        "ocr_text": str(raw.get("ocr_text") or ""),
        "headings": list_or_empty(raw.get("headings")),
        "tables": list_or_empty(raw.get("tables")),
        "figures": list_or_empty(raw.get("figures")),
        "warnings": list_or_empty(raw.get("warnings")),
        "document_type_hints": list_or_empty(raw.get("document_type_hints")),
        "topics": list_or_empty(raw.get("topics")),
    }


def list_or_empty(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def extract_page_with_retries(
    image_path: Path,
    prompt: str,
    api_key: str,
    model: str,
    timeout: int,
    attempts: int,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return call_gemini(image_path, prompt, api_key, model, timeout)
        except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(min(30, 2**attempt))
    return empty_page_result(f"Gemini extraction failed after {attempts} attempts: {last_error}")


def markdown_for_document(doc: dict[str, Any]) -> str:
    lines: list[str] = [
        f"# {doc.get('title_guess') or doc['doc_id']}",
        "",
        f"- Source PDF: `{doc['source_pdf']}`",
        f"- Pages: {doc['page_count']}",
        f"- Processed: {doc['processed_at']}",
        "",
    ]
    for page in doc["pages"]:
        lines.extend([f"## Page {page['page_number']}", ""])
        if page["headings"]:
            lines.extend(["### Headings", ""])
            lines.extend(f"- {heading}" for heading in page["headings"])
            lines.append("")
        text = page.get("ocr_text", "").strip()
        if text:
            lines.extend(["### Text", "", text, ""])
        if page["tables"]:
            lines.extend(["### Tables", ""])
            for index, table in enumerate(page["tables"], start=1):
                lines.append(f"#### Table {index}: {table.get('title', '') if isinstance(table, dict) else ''}".rstrip())
                lines.append("")
                lines.append("```json")
                lines.append(json.dumps(table, ensure_ascii=False, indent=2))
                lines.append("```")
                lines.append("")
        if page["figures"]:
            lines.extend(["### Figures", ""])
            for figure in page["figures"]:
                if isinstance(figure, dict):
                    kind = figure.get("kind") or "figure"
                    desc = figure.get("description") or ""
                    lines.append(f"- **{kind}:** {desc}")
                else:
                    lines.append(f"- {figure}")
            lines.append("")
        if page["warnings"]:
            lines.extend(["### Warnings", ""])
            lines.extend(f"- {warning}" for warning in page["warnings"])
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_chunks(doc_id: str, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for page in pages:
        text_parts = [page.get("ocr_text", "")]
        for figure in page.get("figures", []):
            if isinstance(figure, dict):
                text_parts.append(str(figure.get("description") or ""))
        text = "\n".join(part.strip() for part in text_parts if part and part.strip())
        if not text:
            continue
        chunks.append(
            {
                "chunk_id": f"{doc_id}:p{page['page_number']:03d}",
                "doc_id": doc_id,
                "page_start": page["page_number"],
                "page_end": page["page_number"],
                "text": text,
                "topics": page.get("topics", []),
            }
        )
    return chunks


def guess_title(pdf_path: Path, pages: list[dict[str, Any]]) -> str:
    for page in pages[:2]:
        headings = page.get("headings") or []
        if headings:
            return str(headings[0])
        text = page.get("ocr_text", "").strip()
        if text:
            return text.splitlines()[0][:120]
    return pdf_path.stem


def process_pdf(args: argparse.Namespace, pdf_path: Path, api_key: str | None) -> dict[str, Any]:
    doc_id = slugify_pdf(pdf_path)
    page_count = pdf_page_count(args.pdfinfo_bin, pdf_path)
    rendered_dir = args.output_dir / "pages" / doc_id
    cache_dir = args.output_dir / "cache" / doc_id
    cache_dir.mkdir(parents=True, exist_ok=True)

    pages: list[dict[str, Any]] = []
    max_page = min(page_count, args.limit_pages or page_count)
    for page_number in range(1, max_page + 1):
        image_path = rendered_dir / f"page-{page_number:03d}.png"
        render_page(args.pdftoppm_bin, pdf_path, page_number, image_path, args.dpi)

        cache_path = cache_dir / f"page-{page_number:03d}.json"
        if cache_path.exists() and not args.force:
            raw = json.loads(cache_path.read_text(encoding="utf-8"))
        elif args.render_only:
            raw = empty_page_result("Rendered only; Gemini extraction was not requested.")
        else:
            if not api_key:
                raise SystemExit(
                    "GEMINI_API_KEY is required unless --render-only is used. "
                    "Set it in your shell or in an untracked .env file."
                )
            raw = extract_page_with_retries(
                image_path=image_path,
                prompt=page_prompt(pdf_path, page_number, page_count),
                api_key=api_key,
                model=args.model,
                timeout=args.timeout,
                attempts=args.attempts,
            )
            cache_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        pages.append(normalize_page_result(page_number, raw))
        print(f"{pdf_path.name}: page {page_number}/{page_count} complete", flush=True)

    processed_at = dt.datetime.now(dt.timezone.utc).isoformat()
    doc = {
        "doc_id": doc_id,
        "source_pdf": str(pdf_path),
        "title_guess": guess_title(pdf_path, pages),
        "page_count": page_count,
        "processed_at": processed_at,
        "pages": pages,
    }
    doc["chunks"] = build_chunks(doc_id, pages)
    return doc


def write_outputs(output_dir: Path, docs: list[dict[str, Any]]) -> None:
    json_dir = output_dir / "json"
    markdown_dir = output_dir / "markdown"
    index_dir = output_dir / "index"
    json_dir.mkdir(parents=True, exist_ok=True)
    markdown_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    for doc in docs:
        doc_id = doc["doc_id"]
        (json_dir / f"{doc_id}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (markdown_dir / f"{doc_id}.md").write_text(
            markdown_for_document(doc),
            encoding="utf-8",
        )

    manifest_rows: list[dict[str, Any]] = []
    for json_path in sorted(json_dir.glob("*.json")):
        doc = json.loads(json_path.read_text(encoding="utf-8"))
        manifest_rows.append(
            {
                "doc_id": doc["doc_id"],
                "source_pdf": doc["source_pdf"],
                "title_guess": doc["title_guess"],
                "page_count": doc["page_count"],
                "processed_at": doc["processed_at"],
                "chunks": doc["chunks"],
            }
        )

    with (index_dir / "documents.jsonl").open("w", encoding="utf-8") as handle:
        for row in manifest_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def select_pdfs(input_dir: Path, explicit_pdfs: list[str]) -> list[Path]:
    if explicit_pdfs:
        return [Path(pdf) for pdf in explicit_pdfs]
    return sorted(input_dir.glob("*.pdf"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=REPO_ROOT / "inputs")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "outputs")
    parser.add_argument("--pdf", action="append", default=[], help="Specific PDF path. Repeatable.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    parser.add_argument("--limit-pages", type=int)
    parser.add_argument("--force", action="store_true", help="Re-run Gemini even when page cache exists.")
    parser.add_argument("--render-only", action="store_true", help="Render page PNGs without calling Gemini.")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--pdfinfo-bin")
    parser.add_argument("--pdftoppm-bin")
    return parser


def main() -> int:
    load_env_file(REPO_ROOT / ".env")
    parser = build_parser()
    args = parser.parse_args()
    args.output_dir = args.output_dir.resolve()
    args.input_dir = args.input_dir.resolve()
    args.pdfinfo_bin = find_binary("pdfinfo", args.pdfinfo_bin)
    args.pdftoppm_bin = find_binary("pdftoppm", args.pdftoppm_bin)

    pdfs = select_pdfs(args.input_dir, args.pdf)
    if not pdfs:
        raise SystemExit(f"No PDFs found in {args.input_dir}")

    api_key = os.environ.get("GEMINI_API_KEY")
    docs = [process_pdf(args, pdf.resolve(), api_key) for pdf in pdfs]
    write_outputs(args.output_dir, docs)
    print(f"Wrote outputs for {len(docs)} document(s) to {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
