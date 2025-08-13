# viBS-detector

This repository contains scripts for extracting and parsing references from scientific documents.

## Setup

1.  **Clone the repository:**
    ```bash
    git clone https://github.com/your-username/viBS-detector.git
    cd viBS-detector
    ```

2.  **Install dependencies (using `uv`):**
    ```bash
    uv sync
    ```

## Usage

### Extracting References

The `extract_references.py` script extracts one or more "References" sections from a plain-text document and outputs one reference per line. It uses heuristics to reflow lines that are split across multiple lines in the source.

**Usage:**

```bash
uv run python extract_references.py <input_file_path> <output_file_path>
```

**Behavior and options:**

- Detects headings exactly matching `References` (case-sensitive) on their own line and captures content until the next blank-block or next `References` heading.
- Reflows split references: joins continuation lines (e.g., venue names, lowercase starts, URLs/DOIs) into the preceding reference.
- Emits one reference per line in `<output_file_path>`; there are no CLI flags for this step (heuristics are applied by default).

**Example:**

```bash
uv run python extract_references.py my_document_converted.txt all_extracted_references.txt
```

This reads `my_document_converted.txt` and writes reflowed, one-per-line references to `all_extracted_references.txt`.

### Parsing Citations (default: parse-only)

The `parse_citations.py` script processes a text file containing full references (e.g., output from `extract_references.py`), attempts to extract DOIs, optionally queries the Crossref API for metadata, validates the metadata, and saves the results to a JSON file.

**Parse-only (default, no network):**

```bash
uv run python parse_citations.py <input_references_file> <output_json_file>
```

This reads references, extracts DOIs, parses fields heuristically, and writes JSON.

**Enable Crossref lookups (optional):**

```bash
uv run python parse_citations.py <input_references_file> <output_json_file> --with-crossref
```

This enables Crossref queries and validation; results are merged with heuristics to fill gaps when possible.

Optional: also write a JSON with only the problematic records (missing authors or year):

```bash
uv run python parse_citations.py <input_references_file> <output_json_file> --emit-missing-json
```

The missing-core JSON path is derived by appending `_missing_core.json` to the base of the output filename.

**Options summary:**

- `--with-crossref` (alias `--crossref`): enable Crossref DOI validation and metadata lookup.
- `--emit-missing-json`: save a second JSON containing only records missing authors or year.
- Default (no flags): parse-only mode with no network requests.

#### Output fields

Each parsed entry contains the following normalized fields when available:

- `full_reference`: original reference string
- `source`: `crossref` when metadata populated via API, otherwise `heuristic`
- `authors`: list of author names (e.g., `"Family, Given"`)
- `year`: four-digit publication year
- `title`: article/chapter title
- `journal`: journal or container title
- `volume`: volume number
- `issue`: issue number
- `pages`: page range (e.g., `"123-145"`)
- `article_id`: article number or e-identifier when present
- `url`: URL (from the string or Crossref)
- `doi`: DOI string
- `extracted_doi`: DOI parsed directly from the reference text
- `metadata`: raw Crossref message object when lookups are enabled, otherwise `null`

If `--emit-missing-json` is provided, an additional JSON is written with entries missing core fields (no authors or no year).

## Todo: 

- [ ] Some DOIs are not parsed or confirmed properly. Investigate examples and refine logic. 
    - Example: 10.1289/ehp.1510037 resolves to https://ehp.niehs.nih.gov/doi/10.1289/ehp.1510037
    - But `Allen, J., Macnaughton, P., Satish, U., et al. (2015). Associations of cognitive function scores with carbon dioxide, ventilation, and volatile organic compound exposures in office workers: A controlled exposure study of green and conventional office environments. Environmental Health Perspectives. 124. https://doi.org/10.1289/ehp.1510037`

    is listed as unvalidated.
    
