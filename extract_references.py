import re
import argparse

# ---------------------------
# Heuristics for reflowing references
# ---------------------------

VENUE_STARTS = re.compile(
    r"^(Proceedings|Nature|Science|PLOS|Geophysical|Journal|Earth|Global|Oxford|Geological|Reviews of|Climatic|International|American|Annals|New Phytologist|Marine|Atmosphere|Communications|ICES|ICAS|Climates of the Past|Environmental|Statistics|Astronomy|Hydrometeorology|Communications Earth and Environment)\b",
    re.IGNORECASE,
)

HAS_YEAR = re.compile(r"\((19|20)\d{2}\)")
AUTHOR_LIKE = re.compile(
    r"^(?:[A-Z][A-Za-z\-']+,\s*[A-Z][A-Za-z\.\-\s]*|[A-Z][A-Za-z\-']+\s+[A-Z]\.|[A-Z][a-z]+\s+et\s+al\.|U\.S\.|US\b|United\s+States|Intergovernmental|World|Environmental|Copernicus|Australian|American|Massachusetts|Woods\s+Hole|EPA|IPCC|AR\d+:?)",
)
URL_OR_DOI = re.compile(r"(https?://|doi:|https://doi\.org/)", re.IGNORECASE)


def sanitize_text(s: str) -> str:
    """Light sanitization to normalize common encoding artifacts and whitespace."""
    # Replace common mis-encoded characters from latin-1 text
    replacements = {
        "\r": "",  # normalize newlines
        "Ð": "-",
        "Ñ": "-",
        "Ò": '"',
        "Ó": '"',
        "Õ": "'",
        "": "-",  # em dash
        "": "-",  # en dash
    }
    for k, v in replacements.items():
        s = s.replace(k, v)
    return s


def is_probable_new_reference(line: str) -> bool:
    l = line.strip()
    if not l:
        return False
    # Lines starting with venue/journal names are likely continuations
    if VENUE_STARTS.match(l):
        return False
    # Lines starting with URLs/DOIs are continuations
    if URL_OR_DOI.match(l):
        return False
    if AUTHOR_LIKE.match(l):
        return True
    # If a year appears early in the line, that suggests a new reference
    if HAS_YEAR.search(l[:100]):
        return True
    return False


def should_join_previous(prev: str, curr: str) -> bool:
    """Decide if curr line is a continuation of prev reference."""
    p = prev.rstrip()
    c = curr.lstrip()
    if not p:
        return False
    # If current line looks like a venue/journal start, it's likely a continuation
    if VENUE_STARTS.match(c):
        return True
    # If current line starts lowercase or punctuation, continue
    if c and (not c[0].isalnum() or c[0].islower()):
        return True
    # If previous line seems incomplete sentence and not ending with URL/DOI
    if not p.endswith(('.', '!', '?')) and not URL_OR_DOI.search(p):
        return True
    return False


def reflow_and_split_references(block_text: str):
    """Given a block of references text, return a list of reflowed references.

    Joins lines that appear to be continuations and emits one reference per list item.
    """
    block_text = sanitize_text(block_text)
    lines = [ln.strip() for ln in block_text.splitlines()]
    # Remove empty lines inside block to simplify logic
    lines = [ln for ln in lines if ln]

    refs = []
    curr = ""
    for ln in lines:
        if not curr:
            curr = ln
            continue
        if is_probable_new_reference(ln):
            # Strong signal for a new reference, flush current
            refs.append(curr.strip())
            curr = ln
            continue
        if should_join_previous(curr, ln):
            # Join with a space, but handle hyphenation/dashes
            if curr.endswith(('-', '–', '—')):
                curr = curr.rstrip('-–—') + ln
            else:
                curr = curr + ' ' + ln
        else:
            # Conservatively start a new reference
            refs.append(curr.strip())
            curr = ln
    if curr:
        refs.append(curr.strip())
    return refs

def extract_all_references_from_file(file_path):
    with open(file_path, 'r', encoding='latin-1') as f:
        file_content = f.read()

    all_extracted_references = []

    # Find all occurrences of "References" headings
    references_matches = list(re.finditer(r'^References\s*$', file_content, re.MULTILINE))

    if not references_matches:
        return "No References sections found."

    # Regex to find a sequence of 2 or more blank lines
    blank_lines_pattern = re.compile(r'(?:\n\s*){2,}')

    for i, ref_match in enumerate(references_matches):
        references_start_index = ref_match.end()
        current_block_start_index = references_start_index

        # Determine the search scope for the current references block
        # If it's not the last references section, search until the start of the next references section
        # Otherwise, search until the end of the file.
        if i + 1 < len(references_matches):
            search_scope_end_index = references_matches[i+1].start()
        else:
            search_scope_end_index = len(file_content)

        content_to_search = file_content[current_block_start_index:search_scope_end_index]

        references_end_index_in_block = len(content_to_search) # Default to end of current search scope

        # Search for the first sequence of blank lines within the current content block
        match = blank_lines_pattern.search(content_to_search)

        if match:
            references_end_index_in_block = match.start()

        # Extract the references content for this block
        extracted_block = content_to_search[0:references_end_index_in_block].strip()
        if extracted_block:
            # Reflow inside each block to one-reference-per-line
            refs = reflow_and_split_references(extracted_block)
            all_extracted_references.extend(refs)

    # Join all extracted references into a single string, one per line
    return "\n".join(all_extracted_references)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extracts references from a text file.")
    parser.add_argument("input_file", help="The path to the input file.")
    parser.add_argument("output_file", help="The path to the output file.")
    args = parser.parse_args()

    extracted_text = extract_all_references_from_file(args.input_file)

    if extracted_text and "No References sections found." not in extracted_text:
        with open(args.output_file, 'w', encoding='utf-8') as f:
            f.write(extracted_text)
        print(f"All extracted references written to {args.output_file}")
    else:
        print("No references extracted.")
