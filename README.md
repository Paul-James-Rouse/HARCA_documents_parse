# HARCA PDF Extraction

This repo contains a small pipeline for turning scanned PDF files in `inputs/`
into cleaner Markdown and JSON outputs that are easier to search and query.

The input PDFs are image-only, so the pipeline renders each page to PNG and uses
Gemini vision to extract text, tables, headings, image descriptions, and warnings.

## Setup

Do not commit API keys. Put your key in an untracked `.env` file:

```sh
GEMINI_API_KEY=your_key_here
```

The scripts use only Python's standard library plus Poppler tools. In Codex, the
bundled runtime paths are detected automatically when available.

## Process PDFs

Process a single test document first:

```sh
python3 scripts/process_pdfs.py --pdf "inputs/Inventory.pdf"
```

Process all PDFs:

```sh
python3 scripts/process_pdfs.py
```

Useful options:

```sh
python3 scripts/process_pdfs.py --render-only
python3 scripts/process_pdfs.py --pdf "inputs/Inventory.pdf" --limit-pages 1
python3 scripts/process_pdfs.py --force --pdf "inputs/Inventory.pdf"
```

Outputs are written to:

- `outputs/pages/<doc_id>/page-001.png`
- `outputs/cache/<doc_id>/page-001.json`
- `outputs/json/<doc_id>.json`
- `outputs/markdown/<doc_id>.md`
- `outputs/index/documents.jsonl`

## Search Outputs

After processing, search the generated text locally:

```sh
python3 scripts/search_outputs.py "fire risk external wall"
```

