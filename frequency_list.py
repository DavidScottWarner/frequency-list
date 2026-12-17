"""Count words and two-word phrases across a corpus of documents.

Start the window with:

    python frequency_list.py

The corpus is read the same way Concordance reads it. Nothing in the corpus
folder is changed.
"""

import csv
import json
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# How many rows to keep, the shortest word to count, and the fewest
# organizations an item must appear in before it can be listed.
# Change these numbers if you want a longer list or a different cutoff.
TOP_WORDS = 500
TOP_PHRASES = 300
MIN_WORD_LENGTH = 3
MIN_SOURCES = 3

# Metadata columns Concordance uses for this corpus.
PATH_COLUMN = "file_path"
ORGANIZATION_COLUMN = "organization"

# The part of each document Concordance searches: the title line and the body,
# after formatting marks and web addresses are removed.
USE_HEADERS = True
HEADER_FIELDS = ["title"]
STRIP_FORMATTING = True

# A document counts as English only when the detector names it English.
ENGLISH_NAME = "English"

SUPPORTED_EXTENSIONS = {".txt", ".md", ".docx", ".pdf", ".html", ".htm"}
HEADER_LINE = re.compile(r"^([A-Za-z0-9_]+):[ \t]*(.*)$")
TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-'’][A-Za-z0-9]+)*")
SENTENCE_END = set(".!?。！？\n")
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])"
)
BLOCKCHAIN_RE = re.compile(r"0x[0-9a-f]+")
TERM_COLUMNS = ("category", "term", "stem")
RESULT_COLUMNS = (
    "word_or_phrase",
    "total",
    "proposals",
    "sources",
    "top_source",
    "top_source_share",
    "in_term_list",
    "decision",
    "category",
    "note",
)

# The English stopword list from Concordance's context report.
FUNCTION_WORDS = frozenset(
    """
    a about above after again against all am an and any are aren't as at be because been
    before being below between both but by can can't cannot could couldn't did didn't do
    does doesn't doing don't down during each few for from further had hadn't has hasn't
    have haven't having he he'd he'll he's her here here's hers herself him himself his
    how how's i i'd i'll i'm i've if in into is isn't it it's its itself let's me more
    most my myself no nor not of off on once only or other our ours ourselves out over
    own same she she'd she'll she's should shouldn't so some such than that that's the
    their theirs them themselves then there there's these they they'd they'll they're
    they've this those through to too under until up very was wasn't we we'd we'll we're
    we've were weren't what what's when when's where where's which while who who's whom
    why why's with won't would wouldn't you you'd you'll you're you've your yours
    yourself yourselves
    """.split()
)

_detector = None
RUN_COLOR = "#1f77b4"
RUN_COLOR_ACTIVE = "#155a8a"
NOTE_COLOR = "#767676"


@dataclass
class Settings:
    corpus_folder: str = ""
    metadata_file: str = ""
    term_list: str = ""
    output_folder: str = ""
    english_only: bool = True


@dataclass
class Term:
    category: str
    term: str
    stem: str
    definition: str = ""


@dataclass
class Document:
    absolute_path: str
    file_name: str
    metadata: dict
    parts: list
    language: str


class Bucket:
    def __init__(self):
        self.total = 0
        self.docs = set()
        self.org_counts = Counter()


def preferred_settings_path():
    """Remember window choices outside the project folder and outside the corpus."""
    if sys.platform == "darwin":
        return (
            Path.home()
            / "Library"
            / "Application Support"
            / "Tool 5 Frequency List"
            / "settings.json"
        )
    return Path.home() / ".tool5-frequency-list" / "settings.json"


def is_inside(path, folder):
    """True when path is the folder itself or something inside it."""
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
    except (OSError, ValueError):
        return False
    return True


def settings_path(corpus_folder=""):
    """Return where settings are stored, never inside the corpus folder."""
    path = preferred_settings_path()
    if not corpus_folder or not is_inside(path, corpus_folder):
        return path
    fallback = Path.home() / ".tool5-frequency-list-settings.json"
    if not is_inside(fallback, corpus_folder):
        return fallback
    raise OSError(
        "The settings file would be inside the corpus folder. Choose a different corpus folder."
    )


def expand_path(value):
    value = (value or "").strip()
    if not value:
        return ""
    return str(Path(value).expanduser())


def load_settings():
    settings = Settings()
    path = preferred_settings_path()
    if not path.is_file():
        return settings
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    if not isinstance(data, dict):
        return settings
    settings.corpus_folder = expand_path(data.get("corpus_folder") or "")
    settings.metadata_file = expand_path(data.get("metadata_file") or "")
    settings.term_list = expand_path(data.get("term_list") or "")
    settings.output_folder = expand_path(data.get("output_folder") or "")
    if "english_only" in data:
        settings.english_only = bool(data.get("english_only"))
    return settings


def save_settings(settings):
    payload = {
        "corpus_folder": settings.corpus_folder,
        "metadata_file": settings.metadata_file,
        "term_list": settings.term_list,
        "output_folder": settings.output_folder,
        "english_only": bool(settings.english_only),
    }
    path = settings_path(settings.corpus_folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def validate(settings):
    """Return a plain-language error, or None when the choices can be run."""
    corpus = Path(settings.corpus_folder) if settings.corpus_folder else None
    if corpus is None or not corpus.is_dir():
        return "Choose a corpus folder."

    metadata = Path(settings.metadata_file) if settings.metadata_file else None
    if metadata is None or not metadata.is_file():
        return (
            "Choose a metadata file. It is a CSV with a file_path column "
            "and an organization column."
        )

    if settings.term_list:
        term_list = Path(settings.term_list)
        if not term_list.is_file():
            return (
                "The term list could not be found. "
                "It is a CSV with columns for category, term, and stem."
            )

    if not settings.output_folder:
        return "Choose a folder where the results should be saved."
    output = Path(settings.output_folder)
    if output.exists() and not output.is_dir():
        return "The output location needs to be a folder."
    if is_inside(output, corpus):
        return (
            "The output folder is inside the corpus folder. "
            "Choose a different place so this program does not change your documents."
        )
    return None


def report_status(status, message, current=None, total=None):
    if status is None:
        return
    try:
        status(message, current=current, total=total)
    except TypeError:
        status(message)


def require_openpyxl():
    try:
        import openpyxl  # noqa: F401
    except ImportError as error:
        raise RuntimeError(
            "This program needs the openpyxl library. Install the requirements and try again."
        ) from error


def require_lingua():
    try:
        import lingua  # noqa: F401
    except ImportError as error:
        raise RuntimeError(
            "English detection needs the lingua-language-detector library. "
            "Install the requirements and try again."
        ) from error


def decode_bytes(data):
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")


def read_text_file(path):
    """Read a text file, including one saved with a hidden encoding mark."""
    return decode_bytes(Path(path).read_bytes())


def read_docx(path):
    try:
        from docx import Document
    except ImportError as error:
        raise RuntimeError("Word documents need the python-docx library.") from error

    document = Document(str(path))
    chunks = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            chunks.append(" ".join(cell for cell in cells if cell))
    return "\n".join(chunks)


def read_pdf(path):
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise RuntimeError("PDF files need the pypdf library.") from error

    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    return "\n".join(pages)


def read_html(path):
    try:
        from bs4 import BeautifulSoup
    except ImportError as error:
        raise RuntimeError("HTML files need the beautifulsoup4 library.") from error

    soup = BeautifulSoup(read_text_file(path), "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return soup.get_text("\n")


def read_document(path):
    """Return the plain text of one supported file."""
    extension = Path(path).suffix.lower()
    if extension in {".txt", ".md"}:
        return read_text_file(path)
    if extension == ".docx":
        return read_docx(path)
    if extension == ".pdf":
        return read_pdf(path)
    if extension in {".html", ".htm"}:
        return read_html(path)
    raise RuntimeError(f"This tool cannot read {extension or 'this type of'} files.")


def read_csv_table(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = []
        for row in reader:
            rows.append({key: (value or "") for key, value in row.items() if key})
        return fieldnames, rows


def resolve_document_path(raw_path, corpus_folder, metadata_file):
    """Find a metadata path inside the corpus, beside the metadata file, or one folder up."""
    raw_path = (raw_path or "").strip()
    if not raw_path:
        return None
    candidate = Path(raw_path)
    if candidate.is_absolute() and candidate.is_file():
        return candidate.resolve()
    corpus = Path(corpus_folder)
    places = [corpus / raw_path]
    if metadata_file:
        places.append(Path(metadata_file).parent / raw_path)
    places.append(corpus.parent / raw_path)
    for place in places:
        if place.is_file():
            return place.resolve()
    return None


def list_sources(corpus_folder, metadata_file):
    """Return (resolved path or None, display path, metadata) for each document to read."""
    columns, rows = read_csv_table(metadata_file)
    if PATH_COLUMN not in columns:
        raise RuntimeError(f"The metadata file has no column named {PATH_COLUMN}.")
    if ORGANIZATION_COLUMN not in columns:
        raise RuntimeError(
            f"The metadata file has no column named {ORGANIZATION_COLUMN}."
        )
    sources = []
    for row in rows:
        raw = row.get(PATH_COLUMN, "")
        resolved = resolve_document_path(raw, corpus_folder, metadata_file)
        sources.append((resolved, raw.strip(), row))
    return sources


def split_header(text):
    """Separate opening header lines from the title and the body.

    The opening block starts with a single-word key such as title: or
    scores_total:. Each key line before the first blank line is one header
    field. A line that is not a key continues the previous field, so a wrapped
    title or a wrapped choices list stays with that field. The body is
    everything after the blank line.

    Some files are only header lines and have no blank line at the end. Those
    lines are still the header, and the body is empty. Otherwise keys such as
    scores_total, state, and discussion would be counted as text. An underscore
    is not part of a word, so scores_total would be counted as "scores total".
    """
    lines = text.splitlines()
    if not lines or not HEADER_LINE.match(lines[0].strip("\ufeff").strip()):
        return {}, text
    header = {}
    last_key = None
    for index, line in enumerate(lines):
        if line.strip() == "":
            return header, "\n".join(lines[index + 1 :])
        match = HEADER_LINE.match(line.strip())
        if match:
            last_key = match.group(1).lower()
            header[last_key] = match.group(2).strip()
            continue
        if last_key is None:
            return {}, text
        header[last_key] = (header[last_key] + "\n" + line.strip()).strip()
    return header, ""


def clean_text(text):
    """Remove Markdown marks and web addresses. Link text is kept."""
    if not text:
        return ""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<(https?://[^>\s]+)>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://\S+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bwww\.\S+", " ", text, flags=re.IGNORECASE)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = text.replace("*", "")
    text = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*", "", text)
    text = re.sub(r"(?m)^[ \t]*>[ \t]?", "", text)
    text = re.sub(r"(?<!\w)_|_(?!\w)", "", text)
    return text


def maybe_clean(text, enabled):
    return clean_text(text) if enabled else text


def searched_parts(raw_text):
    """The same stretches of text Concordance searches, plus the language sample."""
    if USE_HEADERS:
        header, body = split_header(raw_text)
        parts = []
        wanted = {field.casefold() for field in HEADER_FIELDS}
        for key, value in header.items():
            if key.casefold() in wanted and value.strip():
                parts.append(
                    {"location": key, "text": maybe_clean(value, STRIP_FORMATTING)}
                )
        parts.append({"location": "body", "text": maybe_clean(body, STRIP_FORMATTING)})
        language_source = maybe_clean(body, STRIP_FORMATTING).strip()
        if not language_source:
            language_source = "\n".join(part["text"] for part in parts)
        return parts, language_source
    text = maybe_clean(raw_text, STRIP_FORMATTING)
    return [{"location": "body", "text": text}], text


def read_documents(corpus_folder, metadata_file, status=None):
    """Read every metadata row. Nothing in the corpus folder is changed."""
    sources = list_sources(corpus_folder, metadata_file)
    documents = []
    missing = []
    unreadable = []
    empty = []
    total = len(sources)
    for index, (resolved, display, metadata) in enumerate(sources, start=1):
        report_status(
            status,
            f"Reading documents: {index:,} of {total:,}",
            index,
            total,
        )
        if resolved is None:
            missing.append(display or "(blank path)")
            continue
        if resolved.suffix.lower() not in SUPPORTED_EXTENSIONS:
            unreadable.append((display, "This file type is not one the tool can read."))
            continue
        try:
            raw_text = read_document(resolved)
        except Exception as error:
            unreadable.append((display, str(error)))
            continue
        if not raw_text or not raw_text.strip():
            empty.append(display)
            continue
        parts, language_source = searched_parts(raw_text)
        documents.append(
            (
                Document(
                    absolute_path=str(resolved),
                    file_name=resolved.name,
                    metadata=dict(metadata),
                    parts=parts,
                    language="",
                ),
                language_source,
            )
        )
    return documents, missing, unreadable, empty


def get_detector():
    global _detector
    if _detector is None:
        from lingua import LanguageDetectorBuilder

        # High accuracy, the same builder Concordance uses. On a large corpus
        # this is slow, which is acceptable because a wrong language would
        # change which documents are counted.
        _detector = LanguageDetectorBuilder.from_all_spoken_languages().build()
    return _detector


def detect_language(text):
    """Name the language of a document. Very short or unclear text is unknown."""
    snippet = (text or "").strip()
    compact = "".join(snippet.split())
    # Chinese and similar writing often have no spaces, so a short word count
    # is not enough to call a document too short to classify.
    if len(snippet.split()) < 5 and len(compact) < 30:
        return "unknown"
    sample = snippet[:4000]
    language = get_detector().detect_language_of(sample)
    if language is None:
        return "unknown"
    confidence = get_detector().compute_language_confidence(sample, language)
    if confidence < 0.35:
        return "unknown"
    return language.name.replace("_", " ").title()


def assign_languages(pending, status=None):
    total = len(pending)
    if not total:
        return []
    report_status(status, "Preparing language detection...")
    get_detector()
    documents = []
    for index, (document, language_source) in enumerate(pending, start=1):
        report_status(
            status,
            f"Detecting languages: {index:,} of {total:,}",
            index,
            total,
        )
        document.language = detect_language(language_source)
        documents.append(document)
    return documents


def include_in_counts(language):
    """Same comparison Concordance uses when the count language is English."""
    return language.casefold() == ENGLISH_NAME.casefold()


def fold_token(token):
    return token.casefold().replace("’", "'")


def is_function_word(token):
    word = fold_token(token)
    return word in FUNCTION_WORDS or word.replace("'", "") in FUNCTION_WORDS


def is_kept_token(token):
    """A counted word: long enough, not a stopword, number, or blockchain address."""
    word = fold_token(token)
    if len(word) < MIN_WORD_LENGTH:
        return False
    if is_function_word(word):
        return False
    if not any(character.isalpha() for character in word):
        return False
    if BLOCKCHAIN_RE.fullmatch(word):
        return False
    return True


def flatten(text):
    return re.sub(r"\s+", " ", text).strip()


def _is_decimal_point(text, index):
    if text[index] != ".":
        return False
    before = text[index - 1] if index > 0 else ""
    after = text[index + 1] if index + 1 < len(text) else ""
    return before.isdigit() and after.isdigit()


def iter_sentences(text):
    start = 0
    for index, character in enumerate(text):
        if character in SENTENCE_END and not (
            character == "." and _is_decimal_point(text, index)
        ):
            chunk = flatten(text[start : index + 1])
            if chunk and chunk.split():
                yield chunk
            start = index + 1
    tail = flatten(text[start:])
    if tail and tail.split():
        yield tail


def prepare_count_text(text):
    """Drop addresses that should not become words. The corpus file is not changed."""
    text = text or ""
    text = re.sub(r"<(https?://[^>\s]+)>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://\S+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bwww\.\S+", " ", text, flags=re.IGNORECASE)
    text = EMAIL_RE.sub(" ", text)
    return text


def count_parts(parts):
    """Count kept words, and adjacent kept pairs that share a sentence."""
    words = Counter()
    phrases = Counter()
    for part in parts:
        text = prepare_count_text(part.get("text") or "")
        for sentence in iter_sentences(text):
            tokens = [fold_token(token) for token in TOKEN_RE.findall(sentence)]
            kept = [is_kept_token(token) for token in tokens]
            for token, keep in zip(tokens, kept):
                if keep:
                    words[token] += 1
            for index in range(len(tokens) - 1):
                if kept[index] and kept[index + 1]:
                    phrases[f"{tokens[index]} {tokens[index + 1]}"] += 1
    return words, phrases


def add_counts(buckets, counts, doc_id, organization):
    for name, count in counts.items():
        bucket = buckets[name]
        bucket.total += count
        bucket.docs.add(doc_id)
        if organization:
            bucket.org_counts[organization] += count


def share_percent(part, whole):
    if whole <= 0:
        return ""
    return round(part * 1000 / whole) / 10.0


def top_organization(bucket):
    """The organization with the most occurrences. Ties break alphabetically."""
    if not bucket.org_counts or bucket.total <= 0:
        return "", ""
    organization = min(
        bucket.org_counts,
        key=lambda name: (-bucket.org_counts[name], name.casefold(), name),
    )
    return organization, share_percent(bucket.org_counts[organization], bucket.total)


def normalize_phrase(text):
    text = fold_token(text).replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def load_terms(path):
    """Read a term list. Blank rows are ignored."""
    path = Path(path)
    try:
        handle = path.open(newline="", encoding="utf-8-sig")
    except OSError as error:
        raise RuntimeError(f"The term list could not be opened: {path}") from error

    with handle:
        reader = csv.DictReader(handle)
        fieldnames = [name.strip().lower() for name in (reader.fieldnames or []) if name]
        missing = [name for name in TERM_COLUMNS if name not in fieldnames]
        if missing:
            raise RuntimeError(
                "The term list needs columns named category, term, and stem. "
                f"This one is missing: {', '.join(missing)}."
            )
        terms = []
        for row in reader:
            lowered = {
                (key or "").strip().lower(): (value or "").strip()
                for key, value in row.items()
                if key
            }
            category = lowered.get("category", "")
            term = lowered.get("term", "")
            stem = lowered.get("stem", "")
            definition = lowered.get("definition", "")
            if category and term:
                terms.append(
                    Term(category=category, term=term, stem=stem, definition=definition)
                )
    if not terms:
        raise RuntimeError("The term list has no terms.")
    return terms


def prepare_term_index(terms):
    """Exact terms, and stems from longest to shortest."""
    exact = {}
    stems = []
    for order, term in enumerate(terms):
        key = normalize_phrase(term.term)
        if key and key not in exact:
            exact[key] = term.category
        stem = fold_token(term.stem.strip()) if term.stem and term.stem.strip() else ""
        if stem:
            stems.append((stem, term.category, order))
    stems.sort(key=lambda item: (-len(item[0]), item[2]))
    return exact, stems


def category_for_word(word, exact, stems):
    """The term's own category, or the category of the longest matching stem."""
    key = normalize_phrase(word)
    if key in exact:
        return exact[key]
    folded = fold_token(word)
    for stem, category, _order in stems:
        if folded.startswith(stem):
            return category
    return ""


def category_for_phrase(phrase, exact):
    return exact.get(normalize_phrase(phrase), "")


def ranked_items(buckets, limit):
    passing = (
        item for item in buckets.items() if len(item[1].org_counts) >= MIN_SOURCES
    )
    ordered = sorted(
        passing,
        key=lambda item: (-len(item[1].docs), -item[1].total, item[0]),
    )
    if limit < 0:
        return ordered
    return ordered[:limit]


def build_rows(buckets, limit, exact, stems, is_phrase):
    rows = []
    for name, bucket in ranked_items(buckets, limit):
        organization, share = top_organization(bucket)
        if is_phrase:
            category = category_for_phrase(name, exact)
        else:
            category = category_for_word(name, exact, stems)
        rows.append(
            {
                "word_or_phrase": name,
                "total": bucket.total,
                "proposals": len(bucket.docs),
                "sources": len(bucket.org_counts),
                "top_source": organization,
                "top_source_share": share,
                "in_term_list": category,
                "decision": "",
                "category": "",
                "note": "",
            }
        )
    return rows


def text_counted_description():
    if USE_HEADERS:
        fields = ", ".join(HEADER_FIELDS) if HEADER_FIELDS else "none"
        scope = f"Header fields ({fields}) and the body"
    else:
        scope = "The whole document"
    if STRIP_FORMATTING:
        scope += ". Formatting marks and web addresses are removed first"
    return scope


def run_folder(output_folder, when):
    """A new dated folder. Add a suffix only when that name is already taken."""
    root = Path(output_folder)
    root.mkdir(parents=True, exist_ok=True)
    stamp = when.strftime("%Y-%m-%d_%H-%M-%S")
    destination = root / stamp
    suffix = 2
    while destination.exists():
        destination = root / f"{stamp}-{suffix}"
        suffix += 1
    return destination


def format_sheet(sheet, widths):
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    last_row = max(sheet.max_row, 1)
    last_column = get_column_letter(max(sheet.max_column, 1))
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{last_column}{last_row}"
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for index, name in enumerate(RESULT_COLUMNS, start=1):
        letter = get_column_letter(index)
        if name in widths:
            sheet.column_dimensions[letter].width = widths[name]
    share_index = RESULT_COLUMNS.index("top_source_share") + 1
    for cell in sheet.iter_rows(min_row=2, min_col=share_index, max_col=share_index):
        if isinstance(cell[0].value, float):
            cell[0].number_format = "0.0"


def write_workbook(path, word_rows, phrase_rows, settings_rows):
    from openpyxl import Workbook

    workbook = Workbook()
    words = workbook.active
    words.title = "Words"
    phrases = workbook.create_sheet("Phrases")
    settings = workbook.create_sheet("Run settings")

    widths = {
        "word_or_phrase": 42,
        "total": 12,
        "proposals": 14,
        "sources": 12,
        "top_source": 32,
        "top_source_share": 16,
        "in_term_list": 32,
        "decision": 16,
        "category": 28,
        "note": 36,
    }
    for sheet, rows in ((words, word_rows), (phrases, phrase_rows)):
        sheet.append(list(RESULT_COLUMNS))
        for row in rows:
            sheet.append([row.get(name, "") for name in RESULT_COLUMNS])
        format_sheet(sheet, widths)

    settings.append(["Setting", "Value"])
    for setting, value in settings_rows:
        settings.append([setting, value])
    settings.freeze_panes = "A2"
    settings.auto_filter.ref = f"A1:B{max(settings.max_row, 1)}"
    from openpyxl.styles import Font

    for cell in settings[1]:
        cell.font = Font(bold=True)
    settings.column_dimensions["A"].width = 42
    settings.column_dimensions["B"].width = 88
    workbook.save(path)


def empty_corpus_message(missing, unreadable, empty, non_english):
    parts = []
    if missing:
        parts.append(f"{len(missing)} listed files could not be found")
    if unreadable:
        parts.append(f"{len(unreadable)} files could not be read")
    if empty:
        parts.append(f"{len(empty)} files had no text")
    if non_english:
        parts.append(f"{non_english} documents were left out as non-English")
    detail = "; ".join(parts) if parts else "none of the files could be used"
    hint = ""
    if unreadable:
        hint = " " + unreadable[0][1]
    return f"No documents were included ({detail}).{hint}"


def execute(settings, status=None):
    """Count the corpus and write frequency_list.xlsx. Return the dated folder."""
    status = status or (lambda message, current=None, total=None: None)
    problem = validate(settings)
    if problem:
        raise RuntimeError(problem)
    require_openpyxl()
    if settings.english_only:
        require_lingua()

    report_status(status, "Finding documents...")
    pending, missing, unreadable, empty = read_documents(
        settings.corpus_folder,
        settings.metadata_file,
        status,
    )
    non_english = 0
    if settings.english_only:
        documents = assign_languages(pending, status)
        included = []
        for document in documents:
            if include_in_counts(document.language):
                included.append(document)
            else:
                non_english += 1
    else:
        included = [document for document, _source in pending]

    if not included:
        raise RuntimeError(empty_corpus_message(missing, unreadable, empty, non_english))

    terms = []
    if settings.term_list:
        report_status(status, "Reading the term list...")
        terms = load_terms(settings.term_list)
    exact, stems = prepare_term_index(terms)

    word_buckets = defaultdict(Bucket)
    phrase_buckets = defaultdict(Bucket)
    total = len(included)
    for index, document in enumerate(included, start=1):
        report_status(status, f"Counting words: {index:,} of {total:,}", index, total)
        words, phrases = count_parts(document.parts)
        organization = (document.metadata.get(ORGANIZATION_COLUMN) or "").strip()
        add_counts(word_buckets, words, index, organization)
        add_counts(phrase_buckets, phrases, index, organization)

    word_rows = build_rows(word_buckets, TOP_WORDS, exact, stems, is_phrase=False)
    phrase_rows = build_rows(phrase_buckets, TOP_PHRASES, exact, stems, is_phrase=True)

    report_status(status, "Writing the results...")
    moment = datetime.now()
    folder = run_folder(settings.output_folder, moment)
    folder.mkdir()
    try:
        term_display = settings.term_list or "none"
        settings_rows = [
            ("Date and time", moment.strftime("%Y-%m-%d %H:%M:%S")),
            ("Corpus folder", settings.corpus_folder),
            ("Metadata file", settings.metadata_file),
            ("Term list file", term_display),
            ("English only", "yes" if settings.english_only else "no"),
            ("Documents included", len(included)),
            ("Documents left out as non-English", non_english),
            ("Words listed", len(word_rows)),
            ("Phrases listed", len(phrase_rows)),
            ("Minimum word length", MIN_WORD_LENGTH),
            ("Minimum sources", MIN_SOURCES),
            ("Word list limit", TOP_WORDS),
            ("Phrase list limit", TOP_PHRASES),
            ("Documents missing", len(missing)),
            ("Documents unreadable", len(unreadable)),
            ("Documents empty", len(empty)),
            ("Text counted", text_counted_description()),
        ]
        write_workbook(folder / "frequency_list.xlsx", word_rows, phrase_rows, settings_rows)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


class AccentButton(tk.Frame):
    """A colored Run button. Standard Mac buttons ignore a background color."""

    def __init__(self, parent, text, command):
        super().__init__(parent, bg=RUN_COLOR, padx=18, pady=8, cursor="hand2")
        self._command = command
        self._enabled = True
        self.label = tk.Label(
            self,
            text=text,
            bg=RUN_COLOR,
            fg="white",
            font=("TkDefaultFont", 14, "bold"),
            cursor="hand2",
        )
        self.label.pack()
        self.bind("<Button-1>", self._click)
        self.label.bind("<Button-1>", self._click)
        for widget in (self, self.label):
            widget.bind(
                "<Enter>",
                lambda _event: self._paint(RUN_COLOR_ACTIVE if self._enabled else self._color()),
            )
            widget.bind("<Leave>", lambda _event: self._paint(self._color()))

    def _color(self):
        return RUN_COLOR if self._enabled else "#9bb8d3"

    def _paint(self, color):
        self.configure(bg=color)
        self.label.configure(bg=color)

    def _click(self, _event):
        if self._enabled:
            self._command()

    def config(self, **kwargs):
        state = kwargs.pop("state", None)
        if state is not None:
            self._enabled = str(state) != "disabled"
            self._paint(self._color())
            self.label.configure(fg="white" if self._enabled else "#f4f4f4")
            cursor = "hand2" if self._enabled else "arrow"
            self.configure(cursor=cursor)
            self.label.configure(cursor=cursor)
        if kwargs:
            super().config(**kwargs)

    configure = config


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Frequency List")
        self.root.minsize(720, 560)
        self.root.geometry("880x680")
        self.busy = False
        self._progress_mode = None
        self._progress_lock = threading.Lock()
        self._progress_queued = False
        self._pending_progress = ("Ready.", None, None)
        self.browse_buttons = []
        self._build()
        self._apply(load_settings())
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build(self):
        outer = ttk.Frame(self.root, padding=(16, 12))
        outer.pack(fill=tk.BOTH, expand=True)
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)

        canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0, bg=self.root.cget("bg"))
        scroll = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        form = ttk.Frame(canvas)
        form_id = canvas.create_window((0, 0), window=form, anchor="nw")

        def fit_form(_event=None):
            bbox = canvas.bbox("all")
            if not bbox:
                return
            canvas.configure(scrollregion=bbox)
            visible = canvas.winfo_height()
            if visible > 1 and bbox[3] - bbox[1] <= visible + 1:
                scroll.grid_remove()
            else:
                scroll.grid(row=0, column=1, sticky="ns")

        def fit_width(event):
            canvas.itemconfigure(form_id, width=event.width)
            fit_form()

        form.bind("<Configure>", fit_form)
        canvas.bind("<Configure>", fit_width)
        self._form_canvas = canvas
        canvas.bind("<MouseWheel>", self._on_mousewheel)

        self.corpus_var = tk.StringVar()
        self.metadata_var = tk.StringVar()
        self.term_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.english_var = tk.BooleanVar(value=True)

        self._path_row(form, "Corpus folder", self.corpus_var, self.browse_corpus, first=True)
        self._note(form, "The folder of documents. Files in this folder are only read.")
        self._path_row(form, "Metadata file", self.metadata_var, self.browse_metadata)
        self._note(
            form,
            "A CSV with a file_path column and an organization column. Each row is one document.",
        )
        self._separator(form)
        self._path_row(form, "Term list", self.term_var, self.browse_terms)
        self._note(
            form,
            "Optional. A CSV with columns category, term, stem, and definition.",
        )
        self._separator(form)
        self._path_row(form, "Output folder", self.output_var, self.browse_output)
        self._note(
            form,
            "A new dated folder is created here. Choose a folder outside the corpus.",
        )
        self.english_check = ttk.Checkbutton(
            form,
            text="English only",
            variable=self.english_var,
        )
        self.english_check.pack(anchor="w", pady=(12, 0))
        self._note(
            form,
            "When this is ticked, only documents the language detector calls English are counted.",
        )

        def bind_wheel(widget):
            widget.bind("<MouseWheel>", self._on_mousewheel, add="+")
            for child in widget.winfo_children():
                bind_wheel(child)

        bind_wheel(form)

        bar = ttk.Frame(outer)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Separator(bar, orient="horizontal").pack(fill="x", pady=(0, 12))
        self.run_button = AccentButton(bar, "Run", self.on_run)
        self.run_button.pack(anchor="w")
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=1, value=0)
        self.progress.pack(fill="x", pady=(12, 0))
        self._results_folder = ""
        self.open_results_button = ttk.Button(
            bar,
            text="Open results folder",
            command=self.open_results_folder,
            state="disabled",
        )
        self.open_results_button.pack(anchor="w", pady=(8, 0))
        self.status_var = tk.StringVar(value="Ready.")
        self.status_label = ttk.Label(bar, textvariable=self.status_var, wraplength=780)
        self.status_label.pack(anchor="w", fill="x", pady=(10, 0))

    def _on_mousewheel(self, event):
        raw = getattr(event, "delta", 0) or 0
        try:
            raw = int(raw)
        except (TypeError, ValueError):
            return "break"
        if raw == 0:
            return "break"
        if abs(raw) >= 120:
            self._form_canvas.yview_scroll(int(-raw / 120), "units")
        else:
            self._form_canvas.yview_scroll(-1 if raw > 0 else 1, "units")
        return "break"

    def _path_row(self, parent, label, variable, command, first=False):
        ttk.Label(parent, text=label, font=("TkDefaultFont", 13, "bold")).pack(
            anchor="w", pady=((0 if first else 10), 2)
        )
        line = ttk.Frame(parent)
        line.pack(fill="x")
        line.columnconfigure(0, weight=1)
        ttk.Entry(line, textvariable=variable).grid(row=0, column=0, sticky="ew")
        button = ttk.Button(line, text="Browse…", command=command)
        button.grid(row=0, column=1, padx=(8, 0))
        self.browse_buttons.append(button)

    def _note(self, parent, text):
        ttk.Label(parent, text=text, foreground=NOTE_COLOR, wraplength=780).pack(
            anchor="w", fill="x", pady=(4, 0)
        )

    def _separator(self, parent):
        ttk.Separator(parent, orient="horizontal").pack(fill="x", pady=(14, 4))

    def _apply(self, settings):
        self.corpus_var.set(settings.corpus_folder)
        self.metadata_var.set(settings.metadata_file)
        self.term_var.set(settings.term_list)
        self.output_var.set(settings.output_folder)
        self.english_var.set(bool(settings.english_only))

    def read_settings(self):
        return Settings(
            corpus_folder=expand_path(self.corpus_var.get()),
            metadata_file=expand_path(self.metadata_var.get()),
            term_list=expand_path(self.term_var.get()),
            output_folder=expand_path(self.output_var.get()),
            english_only=bool(self.english_var.get()),
        )

    def initial_dir(self, current):
        path = Path(current).expanduser() if current else None
        if path and path.is_dir():
            return str(path)
        if path and path.parent.is_dir():
            return str(path.parent)
        return str(Path.home())

    def browse_corpus(self):
        chosen = filedialog.askdirectory(
            title="Choose the corpus folder",
            initialdir=self.initial_dir(self.corpus_var.get()),
        )
        if chosen:
            self.corpus_var.set(chosen)

    def browse_metadata(self):
        chosen = filedialog.askopenfilename(
            title="Choose the metadata file",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialdir=self.initial_dir(self.metadata_var.get() or self.corpus_var.get()),
        )
        if chosen:
            self.metadata_var.set(chosen)

    def browse_terms(self):
        chosen = filedialog.askopenfilename(
            title="Choose the term list",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialdir=self.initial_dir(self.term_var.get() or self.metadata_var.get()),
        )
        if chosen:
            self.term_var.set(chosen)

    def browse_output(self):
        chosen = filedialog.askdirectory(
            title="Choose the output folder",
            initialdir=self.initial_dir(self.output_var.get()),
        )
        if chosen:
            self.output_var.set(chosen)

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.run_button.config(state=state)
        for button in self.browse_buttons:
            button.config(state=state)
        self.english_check.config(state=state)

    def apply_progress(self, message, current, total):
        self.status_var.set(message)
        if total:
            if self._progress_mode != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate")
                self._progress_mode = "determinate"
            self.progress.configure(maximum=max(int(total), 1), value=int(current or 0))
        elif self._progress_mode != "indeterminate":
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
            self._progress_mode = "indeterminate"

    def flush_progress(self):
        with self._progress_lock:
            message, current, total = self._pending_progress
            self._progress_queued = False
        try:
            if self.root.winfo_exists():
                self.apply_progress(message, current, total)
        except tk.TclError:
            pass

    def post_progress(self, message, current=None, total=None):
        with self._progress_lock:
            self._pending_progress = (message, current, total)
            if self._progress_queued:
                return
            self._progress_queued = True
        try:
            self.root.after(0, self.flush_progress)
        except tk.TclError:
            with self._progress_lock:
                self._progress_queued = False

    def on_main(self, callback):
        try:
            if self.root.winfo_exists():
                self.root.after(0, callback)
        except tk.TclError:
            pass

    def end_run(self, message, filled):
        try:
            if not self.root.winfo_exists():
                return
            self.progress.stop()
            self._progress_mode = "determinate"
            self.progress.configure(mode="determinate", maximum=1, value=1 if filled else 0)
            self.status_var.set(message)
            self.set_busy(False)
        except tk.TclError:
            return

    def on_run(self):
        if self.busy:
            return
        settings = self.read_settings()
        problem = validate(settings)
        if problem:
            messagebox.showerror("Frequency List", problem, parent=self.root)
            return
        try:
            save_settings(settings)
        except OSError as error:
            messagebox.showerror("Frequency List", str(error), parent=self.root)
            return
        self.set_busy(True)
        self.apply_progress("Starting...", None, None)

        def work():
            try:
                folder = execute(settings, status=self.post_progress)
            except Exception as error:
                self.on_main(lambda error=error: self.run_failed(error))
            else:
                self.on_main(lambda folder=folder: self.run_finished(folder))

        threading.Thread(target=work, daemon=True).start()

    def run_failed(self, error):
        if isinstance(error, RuntimeError):
            text = str(error).strip() or "Something went wrong."
        else:
            text = str(error).strip() or "Something went wrong."
        self.end_run(text, filled=False)
        messagebox.showerror("Frequency List", text, parent=self.root)

    def open_results_folder(self):
        folder = self._results_folder
        if folder and Path(folder).is_dir():
            subprocess.run(["open", folder], check=False)

    def run_finished(self, folder):
        self._results_folder = str(folder)
        self.open_results_button.config(state="normal")
        message = f"Done. Results saved to {folder}."
        self.end_run(message, filled=True)
        messagebox.showinfo("Frequency List", f"Saved results to:\n{folder}", parent=self.root)

    def on_close(self):
        try:
            save_settings(self.read_settings())
        except OSError:
            pass
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
