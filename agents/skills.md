# PDF Extraction Skill

Use this workflow when asked to process the HARCA PDFs into cleaner text,
Markdown, JSON, page images, and searchable local chunks.

## Preconditions

- Work from the repository root.
- Keep secrets out of git. The Gemini key must live in `.env` as
  `GEMINI_API_KEY=...`; never print it, commit it, or copy it into docs.
- Generated outputs are ignored by git and should normally stay under `outputs/`.

## Run A Smoke Test

Start with the one-page inventory PDF:

```sh
python3 scripts/process_pdfs.py --pdf "inputs/Inventory.pdf"
```

If checking rendering only, avoid Gemini/API calls:

```sh
python3 scripts/process_pdfs.py --pdf "inputs/Inventory.pdf" --render-only
```

Confirm these files are created:

- `outputs/pages/<doc_id>/page-001.png`
- `outputs/json/<doc_id>.json`
- `outputs/markdown/<doc_id>.md`
- `outputs/index/documents.jsonl`

## Process All PDFs

After the smoke test succeeds:

```sh
python3 scripts/process_pdfs.py
```

The processor caches per-page Gemini results in `outputs/cache/`, so reruns skip
completed pages. Use `--force` only when intentionally re-extracting pages.

## Search Results

Search the extracted chunks locally:

```sh
python3 scripts/search_outputs.py "fire risk external wall"
```

Useful query examples:

```sh
python3 scripts/search_outputs.py "cladding"
python3 scripts/search_outputs.py "EICR observations"
python3 scripts/search_outputs.py "significant findings"
```

## Quality Checks

- Open a rendered PNG for any questionable page and compare it to the Markdown.
- Check at least one title/cover page, one table-heavy page, one image-heavy
  page, one low-quality scan, and one final/signature page.
- If Gemini returns empty or malformed data, rerun the affected PDF with `--force`
  after confirming the key and network access are working.

