import argparse
import json
import os
import re
import requests
import unicodedata
from urllib.parse import urlparse

# ---------------------------
# String helpers
# ---------------------------

def normalize_string(s):
    """Normalizes a string by converting to lowercase, removing diacritics, and non-alphanumeric characters."""
    if not isinstance(s, str):
        return ""
    # Normalize to NFD (Canonical Decomposition) and remove combining characters
    s = ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')
    # Encode to ASCII and decode back to remove non-ASCII characters (like umlauts)
    s = s.encode('ascii', 'ignore').decode('utf-8')
    # Convert to lowercase and remove non-alphanumeric characters (keep spaces for now)
    s = re.sub(r'[^a-z0-9\s]', '', s.lower())
    return s

# ---------------------------
# Heuristic parsing helpers
# ---------------------------

URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
YEAR_PATTERN = re.compile(r"\b(19|20)\d{2}\b")


def split_authors(authors_str):
    """Split an author string into a list of names.
    Tries to preserve patterns like 'Last, F.' or 'Last, First M.' as single authors.
    """
    if not authors_str:
        return []
    s = authors_str.strip()
    # Remove trailing 'et al.'
    s = re.sub(r"\bet\.?\s*al\.?\b", "", s, flags=re.IGNORECASE)
    # Normalize connectors
    s = re.sub(r"\s+(?:&|and)\s+", ", ", s, flags=re.IGNORECASE)
    # First, if semicolons exist, treat them as definitive separators
    if ";" in s:
        raw = [p.strip().strip('.') for p in s.split(";") if p.strip()]
        return [r for r in raw if r]
    # Otherwise, tokenize by commas and group pairs where the second token looks like initials/names
    tokens = [t.strip() for t in s.split(",")]
    authors = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        # A token looks like initials/name part if it is short or mostly initials (e.g., 'J.', 'J P', 'John P.')
        def looks_like_name_tail(x):
            if not x:
                return False
            x = x.strip()
            # Allow combinations of capitalized words and initials with periods
            return bool(re.match(r"^([A-Z][a-z\-']+|[A-Z]\.)+(?:\s+[A-Z][a-z\-']+|\s*[A-Z]\.)*$", x))

        if nxt and looks_like_name_tail(nxt):
            author = f"{t}, {nxt}".strip().strip('.')
            authors.append(author)
            i += 2
        else:
            if t:
                authors.append(t.strip().strip('.'))
            i += 1
    # Remove empties
    return [a for a in authors if a]


def parse_reference_heuristic(full_reference):
    """Best-effort parsing of a reference string into structured fields when Crossref is not used or fails."""
    # URL(s)
    urls = URL_PATTERN.findall(full_reference)
    url = urls[0] if urls else None

    # DOI from raw string
    doi = extract_doi(full_reference)

    # Year: prefer year in parentheses like (2020)
    year = None
    m_paren_year = re.search(r"\((\d{4})\)", full_reference)
    if m_paren_year:
        year = m_paren_year.group(1)
    else:
        m = YEAR_PATTERN.search(full_reference)
        if m:
            year = m.group(0)

    # Try to capture authors before the year
    authors = []
    if year:
        m = re.match(rf"^(?P<authors>.+?)\s*[\(\[]?{year}[\)\]]?", full_reference)
        if m:
            authors_text = m.group('authors')
            # Trim leading numerals/bullets
            authors_text = re.sub(r"^\s*\d+\.?\s*", "", authors_text)
            authors = split_authors(authors_text)

    # Title: often between year and the next period.
    title = None
    if year:
        # After year close paren + period
        m = re.search(rf"\b{year}\b\)?\.?\s*(?P<title>[^\.]+?)\.", full_reference)
        if m:
            title = m.group('title').strip()
    if not title:
        # Fallback: take the first sentence after any author list chunk
        parts = [p.strip() for p in re.split(r"\.\s+", full_reference) if p.strip()]
        if len(parts) > 1:
            title = parts[1]

    # Journal, volume, issue, pages/article id: heuristic after title
    journal = None
    volume = None
    issue = None
    pages = None
    article_id = None

    # Try to locate segment after the title period
    if title and title in full_reference:
        tail = full_reference.split(title, 1)[-1]
        # Remove leading punctuation and spaces
        tail = re.sub(r"^[\s\.,;:-]+", " ", tail).strip()
        # The journal is often the next token before a comma or period
        m = re.match(r"(?P<journal>[^\.,]+)", tail)
        if m:
            journal = m.group('journal').strip()
        # Volume/issue like 12(3) or 12
        m = re.search(r"(?P<vol>\d+)\s*\((?P<iss>\d+)\)", tail)
        if m:
            volume = m.group('vol')
            issue = m.group('iss')
        else:
            m = re.search(r"\bvol\.?\s*(?P<vol>\d+)|\b(?P<vol2>\d{1,4})\b", tail, re.IGNORECASE)
            if m:
                volume = m.group('vol') or m.group('vol2')
        # Pages or article id: ranges like 123-145, 123–145, or e12345
        m = re.search(r"(?P<pages>\b\d+\s*[–-]\s*\d+\b)", tail)
        if m:
            pages = m.group('pages').replace('–', '-')
        else:
            m = re.search(r"\b(e|art\.?|article)\s*[-\s]?\s*(?P<aid>[A-Za-z]?\d+)\b", tail, re.IGNORECASE)
            if m:
                article_id = m.group('aid')

    return {
        'authors': authors,
        'year': year,
        'title': title,
        'journal': journal,
        'volume': volume,
        'issue': issue,
        'pages': pages,
        'article_id': article_id,
        'url': url,
        'doi': doi,
    }


def fields_from_crossref(metadata):
    """Map Crossref message fields into our normalized structure."""
    if not metadata:
        return {}
    # Authors
    authors = []
    for a in metadata.get('author', []) or []:
        given = a.get('given') or ''
        family = a.get('family') or ''
        name = (family + (', ' + given if given else '')).strip(', ')
        if name:
            authors.append(name)
    # Year
    year = None
    for key in ['published-print', 'published-online', 'issued']:
        if key in metadata and metadata[key].get('date-parts'):
            year = str(metadata[key]['date-parts'][0][0])
            break
    # Fields
    title = None
    if isinstance(metadata.get('title'), list) and metadata['title']:
        title = metadata['title'][0]
    journal = None
    if isinstance(metadata.get('container-title'), list) and metadata['container-title']:
        journal = metadata['container-title'][0]
    volume = metadata.get('volume')
    issue = metadata.get('issue')
    pages = metadata.get('page')
    article_id = metadata.get('article-number') or metadata.get('article')
    url = metadata.get('URL')
    doi = metadata.get('DOI')
    publisher = metadata.get('publisher')

    return {
        'authors': authors,
        'year': year,
        'title': title,
        'journal': journal,
        'volume': volume,
        'issue': issue,
        'pages': pages,
        'article_id': article_id,
        'url': url,
        'doi': doi,
        'publisher': publisher,
    }


def merge_fields(primary, fallback):
    """Merge two field dicts, preferring non-empty values from primary."""
    out = dict(fallback or {})
    for k, v in (primary or {}).items():
        if v not in (None, "", [], {}):
            out[k] = v
    return out


# ---------------------------
# Categorization helpers
# ---------------------------

def _domain_from_url(url: str) -> str | None:
    if not url:
        return None
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return None


def _looks_like_publisher(name: str) -> bool:
    if not name:
        return False
    n = name.lower()
    publisher_keywords = [
        'press', 'university press', 'oxford university press', 'cambridge university press',
        'elsevier', 'springer', 'wiley', 'routledge', 'sage', 'mit press', 'harvard university press',
        'palgrave', 'taylor & francis', 'crc press'
    ]
    return any(k in n for k in publisher_keywords)


def classify_category(full_reference: str, fields: dict, metadata: dict | None = None) -> str:
    """Classify a reference into a broad category.

    Categories (best-effort):
    - journal_article, conference_paper, book, book_chapter, thesis, report,
      preprint, dataset, website, blog, legal_case, news_article, standard, other
    """
    fr_l = (full_reference or "").lower()
    url = fields.get('url')
    domain = _domain_from_url(url)
    journal = (fields.get('journal') or "").lower() if fields.get('journal') else None
    publisher = (fields.get('publisher') or "").lower() if fields.get('publisher') else None
    doi = fields.get('doi') or fields.get('extracted_doi')

    # 1) Trust Crossref 'type' when present
    cr_type = (metadata or {}).get('type') if metadata else None
    if cr_type:
        mapping = {
            'journal-article': 'journal_article',
            'journal': 'journal_article',
            'proceedings-article': 'conference_paper',
            'proceedings': 'conference_paper',
            'book': 'book',
            'monograph': 'book',
            'book-chapter': 'book_chapter',
            'book-section': 'book_chapter',
            'reference-book': 'book',
            'report': 'report',
            'posted-content': 'preprint',
            'dataset': 'dataset',
            'dissertation': 'thesis',
            'thesis': 'thesis',
            'standard': 'standard',
            'reference-entry': 'reference_entry',
        }
        if cr_type in mapping:
            return mapping[cr_type]

    # 2) Legal cases: check early so weak 'journal' doesn't override
    # Strong case name pattern: Party v. Party
    if re.search(r"\b[A-Z][\w'’\-]+\s+v\.?\s+[A-Z][\w'’\-]+\b", full_reference):
        return 'legal_case'
    # Reporter citation patterns (e.g., 549 U.S. 497, 410 F.3d 123, 42 S. Ct. 13)
    if re.search(r"\b\d+\s+(U\.S\.|S\.\s?Ct\.|L\.\s?Ed\.?\s?\d*|F\.\s?\d?d|F\.\s?Supp\.?\s?\d*)\s+\d+\b", full_reference):
        return 'legal_case'
    # Known legal domains
    if domain and any(d in domain for d in ['oyez.org','supremecourt.gov','law.cornell.edu','casetext.com','scholar.google.com']):
        return 'legal_case'

    # 3) Preprint/dataset early
    if url and ("arxiv.org" in url.lower() or re.search(r"\b(preprint)\b", fr_l)):
        return 'preprint'
    if url and any(d in url.lower() for d in ["zenodo.org", "figshare.com", "datadryad.org", "dx.doi.org/10.5061", "doi.org/10.5281/zenodo"]):
        return 'dataset'

    # Thesis/dissertation
    if re.search(r"\b(thesis|dissertation)\b", fr_l):
        return 'thesis'

    # Book chapter cues: patterns with "In ... (Eds.)" or explicit 'chapter'
    if re.search(r"\b(in)\s+[^\.]+\b(ed\.?s?\.|editors?|eds\.?)+\b", fr_l) or re.search(r"\bchapter\b", fr_l):
        return 'book_chapter'

    # Book cues: publisher-like tokens and no strong journal signals
    journal_looks_like_publisher = bool(journal and _looks_like_publisher(journal))
    if (journal_looks_like_publisher or _looks_like_publisher(fr_l) or publisher) and not (fields.get('volume') or fields.get('issue') or fields.get('pages') or doi):
        return 'book'

    # Reports and white papers
    if re.search(r"\b(technical report|working paper|white paper|report)\b", fr_l):
        return 'report'

    # News articles
    if domain and any(nd in domain for nd in [
        'nytimes.com','washingtonpost.com','theguardian.com','bbc.co.uk','bbc.com','cnn.com','reuters.com','apnews.com','bloomberg.com'
    ]):
        return 'news_article'

    # Website/blog distinction (prefer over weak journal if no strong journal cues)
    has_strong_journal_cue = bool(doi) or bool(fields.get('volume') or fields.get('issue') or fields.get('pages'))
    if url and not has_strong_journal_cue:
        if domain and ("blog" in domain or any(b in domain for b in [
            'medium.com','substack.com','wordpress.com','blogspot.','dev.to'
        ]) or "/blog" in url.lower()):
            return 'blog'
        # Government/NGO sites (optional granularity)
        if domain and (domain.endswith('.gov') or domain.endswith('.gov.uk') or any(g in domain for g in ['who.int','un.org','epa.gov','europa.eu'])):
            return 'website'
        return 'website'

    # 4) Conference-like containers
    if journal and re.search(r"\b(proc(?:eedings)?|conference|symposium|workshop)\b", journal):
        return 'conference_paper'

    # 5) Journal article if strong cues and container not a publisher
    if journal and not journal_looks_like_publisher and (has_strong_journal_cue or len(journal) > 3):
        return 'journal_article'

    # Conference cues in free text
    if re.search(r"\b(proc(?:eedings)?|conference|symposium|workshop)\b", fr_l):
        return 'conference_paper'

    return 'other'


def derive_missing_json_path(output_file):
    base, ext = os.path.splitext(output_file)
    if ext:
        return f"{base}_missing_core.json"
    return f"{output_file}.missing_core.json"


def parse_citations(input_file, output_file, parse_only=False, emit_missing_json=False):
    parsed_references = []
    references_without_doi = []
    missing_core_records = []  # records missing authors or year

    with open(input_file, 'r', encoding='utf-8') as f:
        for line in f:
            full_reference = line.strip()
            if not full_reference:
                continue

            # Heuristic parse first
            heuristic = parse_reference_heuristic(full_reference)
            doi = heuristic.get('doi')
            metadata = None

            if parse_only:
                # Add category based on heuristic fields only
                temp_fields = dict(heuristic)
                temp_fields['full_reference'] = full_reference
                category = classify_category(full_reference, temp_fields, None)
                record = {
                    'full_reference': full_reference,
                    'source': 'heuristic',
                    **heuristic,
                    'category': category,
                    'metadata': None,
                }
                parsed_references.append(record)
                if not record.get('authors') or not record.get('year'):
                    missing_core_records.append(record)
                continue

            found_doi_and_validated = False

            if doi:
                metadata = query_crossref_api(doi, full_reference)
                if metadata:
                    found_doi_and_validated = True

            if not found_doi_and_validated:
                print(f"Attempting full-text search for: {full_reference[:50]}...")
                found_doi = search_doi_via_full_text(full_reference)
                if found_doi:
                    # If full-text search found a DOI, query its metadata to store it
                    # No need for retries here, validation already done in search_doi_via_full_text
                    metadata = query_crossref_api(found_doi, full_reference, retries=1)
                    if metadata:
                        doi = found_doi # Assign the found DOI
                        found_doi_and_validated = True

            # Build normalized record, prefer Crossref fields when available
            crossref_fields = fields_from_crossref(metadata) if metadata else {}
            combined = merge_fields(crossref_fields, heuristic)
            # If Crossref found a different DOI, prefer it
            if metadata and metadata.get('DOI'):
                combined['doi'] = metadata.get('DOI')
            # Ensure URL present from Crossref if available
            if metadata and metadata.get('URL'):
                combined['url'] = metadata.get('URL')

            # Compute category on the merged fields (prefer Crossref when available)
            category = classify_category(full_reference, combined, metadata)
            record = {
                'full_reference': full_reference,
                'source': 'crossref' if metadata else 'heuristic',
                **combined,
                'category': category,
                'extracted_doi': doi,
                'metadata': metadata,
            }

            parsed_references.append(record)

            if not found_doi_and_validated:
                references_without_doi.append(full_reference)
            if not record.get('authors') or not record.get('year'):
                missing_core_records.append(record)

    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(parsed_references, f, indent=4)

    # Write output JSON
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(parsed_references, f, indent=4, ensure_ascii=False)

    # Optionally write missing-core JSON
    if emit_missing_json and missing_core_records:
        missing_json_path = derive_missing_json_path(output_file)
        with open(missing_json_path, 'w', encoding='utf-8') as mf:
            json.dump(missing_core_records, mf, indent=4, ensure_ascii=False)

    if not parse_only:
        if references_without_doi:
            print("\n--- References without a validated DOI after all attempts ---")
            for ref in references_without_doi:
                print(f"- {ref}")
            print("------------------------------------------------------------")
        else:
            print("\nAll references successfully processed with a validated DOI.")

def extract_doi(reference_string):
    # Regex to find common DOI patterns
    # This pattern looks for 'doi:' followed by the DOI, or just the DOI itself
    # It's designed to be broad but might need refinement based on actual data
    doi_match = re.search(r'(?:doi:)?\s*(10.\d{4,9}/[-._;()/:a-zA-Z0-9]+)', reference_string, re.IGNORECASE)
    if doi_match:
        return doi_match.group(1).strip()
    return None

def query_crossref_api(doi, full_reference, retries=3):
    base_url = "https://api.crossref.org/v1/works/"
    current_doi = doi

    for i in range(retries):
        try:
            url = base_url + current_doi
            print(f"Attempting to query CrossRef for DOI: {current_doi} (Attempt {i+1}/{retries})")
            response = requests.get(url, timeout=10) # Using requests for direct API call
            response.raise_for_status()  # Raise an exception for HTTP errors
            data = response.json()

            if data and data.get('status') == 'ok' and 'message' in data:
                metadata = data['message']
                if validate_metadata(metadata, full_reference):
                    print(f"Successfully retrieved and validated metadata for DOI: {current_doi}")
                    return metadata
                else:
                    print(f"Metadata validation failed for DOI: {current_doi}. Retrying with truncated DOI if possible.")
            else:
                print(f"CrossRef API returned an unexpected status or no message for DOI: {current_doi}. Retrying with truncated DOI if possible.")

        except requests.exceptions.RequestException as e:
            print(f"Request failed for DOI {current_doi}: {e}")

        # If validation fails or request fails, try truncating the DOI
        if '/' in current_doi:
            current_doi = current_doi.rsplit('/', 1)[0] # Remove content after last slash
            print(f"Truncating DOI to: {current_doi}")
        else:
            print(f"Cannot truncate DOI further: {current_doi}. Aborting retries.")
            break # No more slashes to truncate

    print(f"Failed to retrieve valid metadata for DOI: {doi} after {retries} attempts.")
    return None

def search_doi_via_full_text(full_reference, retries=1):
    search_url = "https://api.crossref.org/v1/works"
    params = {"query.bibliographic": full_reference, "rows": 1}

    for i in range(retries):
        try:
            print(f"Attempting full-text search for reference: '{full_reference[:50]}...' (Attempt {i+1}/{retries})")
            response = requests.get(search_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            if data and data.get('status') == 'ok' and 'message' in data and 'items' in data['message'] and data['message']['items']:
                item = data['message']['items'][0] # Take the first result
                found_doi = item.get('DOI')
                if found_doi:
                    print(f"Found potential DOI via full-text search: {found_doi}")
                    # Validate this found DOI against the original reference
                    if validate_metadata(item, full_reference):
                        print(f"Validated DOI from full-text search: {found_doi}")
                        return found_doi
                    else:
                        print(f"Validation failed for DOI {found_doi} from full-text search.")
                else:
                    print("No DOI found in full-text search result.")
            else:
                print("Full-text search returned no relevant items.")

        except requests.exceptions.RequestException as e:
            print(f"Full-text search request failed: {e}")
        except Exception as e:
            print(f"An unexpected error occurred during full-text search: {e}")

    print(f"Full-text search failed to find a valid DOI for reference: '{full_reference[:50]}...' ")
    return None

def validate_metadata(metadata, full_reference):
    # Check year
    published_year = None
    if 'published-print' in metadata and 'date-parts' in metadata['published-print'] and metadata['published-print']['date-parts']:
        published_year = str(metadata['published-print']['date-parts'][0][0])
    elif 'published-online' in metadata and 'date-parts' in metadata['published-online'] and metadata['published-online']['date-parts']:
        published_year = str(metadata['published-online']['date-parts'][0][0])

    year_in_reference = re.search(r'\b(19|20)\d{2}\b', full_reference)

    year_match = False
    if published_year and year_in_reference:
        if published_year == year_in_reference.group(0):
            year_match = True
        else:
            print(f"Year mismatch: API year {published_year}, Reference year {year_in_reference.group(0)}")
    elif published_year and not year_in_reference:
        print(f"API returned year {published_year} but no year found in reference.")
    elif not published_year and year_in_reference:
        print(f"Reference has year {year_in_reference.group(0)} but no year found in API metadata.")
    else:
        print("No year found in either API metadata or reference.")

    # Check first author's last name
    author_match = False
    if 'author' in metadata and metadata['author']:
        first_author_surname = metadata['author'][0].get('family')
        if first_author_surname:
            normalized_api_surname = normalize_string(first_author_surname)
            normalized_full_reference = normalize_string(full_reference)

            if normalized_api_surname and normalized_api_surname in normalized_full_reference:
                author_match = True
            else:
                print(f"Author mismatch: Normalized API author surname '{normalized_api_surname}' not found in normalized reference.")
        else:
            print("First author surname not found in API metadata.")
    else:
        print("No author information in API metadata.")

    return year_match and author_match

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Parse references; enable Crossref lookups with --with-crossref.')
    parser.add_argument('input_file', type=str, help='Path to the input text file with one reference per line.')
    parser.add_argument('output_file', type=str, help='Path to the output JSON file.')
    parser.add_argument('--with-crossref', '--crossref', dest='with_crossref', action='store_true',
                        help='Enable Crossref lookups and validation (default is parse-only, no network).')
    parser.add_argument('--emit-missing-json', dest='emit_missing_json', action='store_true',
                        help='Also save a JSON file containing records missing authors or year.')
    args = parser.parse_args()

    parse_citations(
        args.input_file,
        args.output_file,
        parse_only=(not args.with_crossref),
        emit_missing_json=args.emit_missing_json,
    )
