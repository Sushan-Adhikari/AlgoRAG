"""Openly licensed retrieval corpus: verified download, PDF text extraction, deterministic chunking.

Every step is a pure function of the pinned source bytes, so two machines that download the
same files (verified by SHA-256) produce byte-identical chunk files.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Source:
    source_id: str
    title: str
    authors: str
    edition: str
    license: str
    license_url: str
    url: str
    sha256: str
    first_page: int  # 0-based PDF page index of the first main-content page (inclusive)
    last_page: int  # 0-based PDF page index of the last main-content page (inclusive)


# License statements were read from each PDF's own front matter (page index 1) on 2026-12-08.
SOURCES = (
    Source(
        source_id="erickson",
        title="Algorithms",
        authors="Jeff Erickson",
        edition="1st edition, June 2019",
        license="CC BY 4.0",
        license_url="https://creativecommons.org/licenses/by/4.0/",
        url="https://jeffe.cs.illinois.edu/teaching/algorithms/book/Algorithms-JeffE.pdf",
        sha256="00295b82ff725c52a71351a0bb1ee1bdb1584e594a62395d3fb382aefd0f4d42",
        first_page=18,  # Chapter 0, Introduction
        last_page=445,  # end of Chapter 12; the index starts on page 447
    ),
    Source(
        source_id="mcs",
        title="Mathematics for Computer Science",
        authors="Eric Lehman, F. Thomson Leighton, Albert R. Meyer",
        edition="revised 18 May 2015 (MIT OpenCourseWare 6.042J, Spring 2015)",
        license="CC BY-NC-SA 3.0",
        license_url="https://creativecommons.org/licenses/by-nc-sa/3.0/",
        url="https://ocw.mit.edu/courses/6-042j-mathematics-for-computer-science-spring-2015/mit6_042js15_textbook.pdf",
        sha256="a07e73979a55f0be10633fcba12c0195f4475288a9b84331c8eb0de0e0a1571a",
        first_page=9,  # Part I, Proofs
        last_page=900,  # end of Chapter 21; the bibliography starts on page 903
    ),
    Source(
        source_id="dgw",
        title="Introduction to Algorithms and Data Structures",
        authors="Michael J. Dinneen, Georgy Gimel'farb, Mark C. Wilson",
        edition="4th edition, 2016 (open e-book of the text whose 2nd edition was in the V1 corpus)",
        license="CC BY-NC 3.0",
        license_url="https://creativecommons.org/licenses/by-nc/3.0/",
        url="https://www.cs.auckland.ac.nz/textbookCS220/ebook/DGW2016.pdf",
        sha256="f2cd708e031eb62d17b52f258a53a82b07bbed3bcc247ffcf19e0c2e7000e402",
        first_page=14,  # Chapter 1, What is Algorithm Analysis?
        last_page=232,  # end of the appendices (incl. solutions to selected exercises); bibliography follows
    ),
)

# MCS is typeset with MathTime Pro 2 fonts whose PDF text layer uses a private encoding
# (for example "x D y C 1" for "x = y + 1"). These tables were derived by inspecting glyph
# contexts across the book and are applied only to spans set in the named font families.
MATHTIME_SYMBOL = {
    "D": "=", "C": "+", "#": "−", "W": ":", "2": "∈", "j": "|", "f": "{", "g": "}",
    "": "≤", "&": "≥", "8": "∀", "9": "∃", "\\": "∩", "[": "∪", "⇥": "×", "⌘": "≡",
    "¤": "≠", "✓": "⊆", "⇢": "⊂", "⇠": "∼", "h": "⟨", "i": "⟩", "p": "√", "✏": "•",
    "⌅": "∎", "1": "∞", "⇤": "*", "⇡": "≈", "<": "<", ">": ">", "ı": "∘", "…": "∉", "◆": "⊇",
    "˚": "⊕", "˝": "⊗",
}
MATHTIME_SYMBOL_SCRIPT = {**MATHTIME_SYMBOL, "!": "−", "0": "′"}
# Known residual ambiguity: in text-size MT2SY the PDF maps both "·" and "→" to "!".
# The majority reading ("·", e.g. "41 · 41" and "· · ·") is used; see the paper's limitations.
MATHTIME_SYMBOL_TEXT = {**MATHTIME_SYMBOL, "!": "·"}
MATHTIME_ITALIC = {
    ".": "(", "/": ")", ":": ".", ";": ",", "=": "/", "Œ": "[", "ç": "]", "!": "ω", "✏": "ε", "ı": "δ",
    # Verified against MCS's own definitions, e.g. "yet another symbol, ‚" (Θ) and "f = -(g)" (Ω), §13.7.
    "‚": "Θ", "-": "Ω", "ä": "!", "˛": "α", "ˇ": "β", "⇡": "π", "⇣": "ζ", "⌫": "ν",
}
# Extensible delimiters and large operators (MT2EX*), e.g. "X i=0" is a summation sign.
MATHTIME_EXTENSIBLE = {"X": "Σ", "Y": "Π", "ˇ": "|", "✓": "(", "◆": ")", "⇥": "[", "⇤": "]"}

LIGATURES = {"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl", "­": ""}
MCS_RUNNING_HEAD = re.compile(r"“mcs” — 2015/5/18 — 1:43 — page [ivxlc\d]+ — #\d+")


def _remap_span(font: str, text: str) -> str:
    if font.startswith(("MT2SYS", "MT2SYF")):
        # In script size "1" is always "∞" (e.g. the upper limit of a sum), so "!1" is the
        # limit subscript "→∞"; every other script "!" is a minus sign (e^{−x}, x^{m−1}).
        text = text.replace("!1", "→1")
        table = MATHTIME_SYMBOL_SCRIPT
    elif font.startswith("MT2EX"):
        table = MATHTIME_EXTENSIBLE
    elif font.startswith("MT2SY"):
        table = MATHTIME_SYMBOL_TEXT
    elif font.startswith(("MT2MI", "MT2BMI")):
        table = MATHTIME_ITALIC
    elif font.startswith("stmary"):
        table = STMARYRD  # Erickson writes directed edges u→v with stmaryrd's short arrow
    elif font.startswith("CMEX") or font.endswith("-Ex"):
        table = TEX_EXTENSIBLE
    else:
        return text
    return "".join(table.get(ch, ch) for ch in text)


# Other TeX math fonts whose glyphs sit at control-character code points in the text layer.
STMARYRD = {"\x00": "←", "\x01": "→"}  # stmaryrd \shortleftarrow, \shortrightarrow
TEX_EXTENSIBLE = {"\x00": "(", "\x01": ")", "\x02": "[", "\x03": "]"}  # cmex big delimiters
# Anything still in these ranges after remapping is a bracket-extension piece or figure-label glyph.
UNMAPPED_GLYPHS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ue000-\uf8ff]")


def clean_text(text: str) -> str:
    text = UNMAPPED_GLYPHS.sub("", text)
    for old, new in LIGATURES.items():
        text = text.replace(old, new)
    text = unicodedata.normalize("NFC", text)
    text = MCS_RUNNING_HEAD.sub(" ", text)
    return " ".join(text.split())


SUPERSCRIPT_MAX_SIZE_RATIO = 0.85  # a superscript is set at most this fraction of the line's main size ...
SUPERSCRIPT_MIN_RAISE_RATIO = 0.2  # ... with its baseline raised by at least this fraction of the main size


def _line_text(spans: list[dict]) -> str:
    """Join a line's spans, marking superscripts, which PDF text layers drop (4^x would read "4x").

    A span is a superscript when it is clearly smaller than the line's main text and its baseline is
    clearly raised. PyMuPDF's own superscript flag is not used: it also marks full-size math spans.
    Consecutive superscript spans form one exponent, written ^x (one character) or ^{...}.
    """
    sized = [s for s in spans if s["text"].strip()]
    if not sized:
        return "".join(s["text"] for s in spans)
    main = max(s["size"] for s in sized)
    baseline = max((s for s in sized if s["size"] == main), key=lambda s: len(s["text"]))["origin"][1]

    def is_superscript(span: dict) -> bool:
        return (bool(span["text"].strip()) and span["size"] <= SUPERSCRIPT_MAX_SIZE_RATIO * main
                and baseline - span["origin"][1] >= SUPERSCRIPT_MIN_RAISE_RATIO * main)

    out, exponent = [], []

    def flush() -> None:
        if exponent:
            text = "".join(exponent).strip()
            if set(text) <= {"′", "″", "*", "∗"}:
                out.append(text)  # primes and stars (G′, Σ*) are marks, not exponents
            else:
                out.append(f"^{text}" if len(text) == 1 else f"^{{{text}}}")
            exponent.clear()

    for span in spans:
        text = _remap_span(span["font"], span["text"])
        if is_superscript(span):
            exponent.append(text)
        else:
            flush()
            out.append(text)
    flush()
    return "".join(out)


def extract_pages(pdf_path: Path, source: Source) -> list[dict]:
    """Return main-content pages as [{"page": 1-based PDF page, "text": cleaned text}]."""
    import fitz  # PyMuPDF; imported lazily so analysis-only installs do not need it

    doc = fitz.open(pdf_path)
    pages = []
    for index in range(source.first_page, source.last_page + 1):
        page = doc[index]
        lines = []
        for block in page.get_text("dict", sort=False)["blocks"]:
            for line in block.get("lines", []):
                lines.append(_line_text(line["spans"]))
        text = clean_text("\n".join(lines))
        if text:
            pages.append({"page": index + 1, "text": text})
    return pages


def chunk_pages(source_id: str, pages: list[dict], size: int, overlap: int) -> list[dict]:
    """Fixed windows of whitespace-delimited words over the concatenated page stream.

    Each word remembers its page, so every chunk records the page span it covers.
    Chunk IDs are content-addressed and therefore stable across machines and runs.
    """
    if not 0 <= overlap < size:
        raise ValueError("Require 0 <= overlap < size")
    words, word_pages = [], []
    for page in pages:
        tokens = page["text"].split()
        words.extend(tokens)
        word_pages.extend([page["page"]] * len(tokens))
    chunks, step, start = [], size - overlap, 0
    while start < len(words):
        end = min(start + size, len(words))
        text = " ".join(words[start:end])
        digest = hashlib.sha256(f"{source_id}\0{start}\0{text}".encode("utf-8")).hexdigest()
        chunks.append({
            "chunk_id": f"{source_id}-{start:07d}-{digest[:12]}",
            "source_id": source_id,
            "word_start": start,
            "page_start": word_pages[start],
            "page_end": word_pages[end - 1],
            "n_words": end - start,
            "text": text,
        })
        if end == len(words):
            break
        start += step
    return chunks


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(source: Source, directory: Path) -> Path:
    """Download a source if absent and refuse any file whose SHA-256 differs from the pin."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{source.source_id}.pdf"
    if not path.exists():
        tmp = path.with_suffix(".part")
        request = urllib.request.Request(source.url, headers={"User-Agent": "algorag-corpus-fetch/2"})
        with urllib.request.urlopen(request, timeout=120) as response, tmp.open("wb") as out:
            while block := response.read(1 << 20):
                out.write(block)
        tmp.rename(path)
    actual = sha256_file(path)
    if actual != source.sha256:
        raise ValueError(f"{path}: SHA-256 {actual} does not match pinned {source.sha256}")
    return path


def build(directory: Path, size: int, overlap: int) -> tuple[list[dict], dict]:
    """Fetch, verify, extract and chunk every source. Returns (chunks, manifest)."""
    chunks, manifest_sources = [], []
    for source in SOURCES:
        pages = extract_pages(fetch(source, directory / "pdf"), source)
        source_chunks = chunk_pages(source.source_id, pages, size, overlap)
        chunks.extend(source_chunks)
        manifest_sources.append({
            **asdict(source),
            "pages_with_text": len(pages),
            "words": sum(len(page["text"].split()) for page in pages),
            "chunks": len(source_chunks),
        })
    body = "".join(json.dumps(chunk, ensure_ascii=False, sort_keys=True) + "\n" for chunk in chunks)
    manifest = {
        "schema_version": 2,
        "extractor": "PyMuPDF get_text('dict') with MathTime remap; see algorag/corpus.py",
        "chunk_unit": "whitespace-delimited words",
        "chunk_size_words": size,
        "chunk_overlap_words": overlap,
        "n_chunks": len(chunks),
        "chunks_jsonl_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "sources": manifest_sources,
    }
    return chunks, manifest
