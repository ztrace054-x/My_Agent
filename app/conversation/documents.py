"""Extract bounded plain text from local owner-approved documents."""
from html.parser import HTMLParser
from io import BytesIO
import json
import math
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from app.core.config import reject_constant, unique_object

LINE_MAPPED_CODE = frozenset({".py", ".js", ".ts"})
SOURCE_FORMATS = {".py", ".js", ".ts", ".go", ".rs", ".java", ".c", ".h", ".cpp", ".sql",
                  ".yaml", ".yml", ".toml", ".log"}
FORMATS = {".txt", ".md", ".json", ".html", ".htm", ".docx", ".pdf"} | SOURCE_FORMATS
MAX_TEXT = 512_000
MAX_XML = 2_000_000
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class VisibleHTML(HTMLParser):
    hidden_tags = {"script", "style", "template", "noscript", "iframe", "svg", "head"}
    blocks = {"p", "div", "li", "br", "tr", "section", "article", "td", "main", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []
        self.heading = None

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden_tags:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.parts.append("\n" + "#" * int(tag[1]) + " ")
            self.heading = tag
        elif tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == self.heading:
            self.heading = None
            self.parts.append("\n")
        elif tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(" ".join(data.split()) + " ")


def docx(raw):
    try:
        with zipfile.ZipFile(BytesIO(raw)) as package:
            matches = [item for item in package.infolist() if item.filename == "word/document.xml"]
            if len(matches) != 1 or matches[0].file_size > MAX_XML:
                raise ValueError("Missing, ambiguous or oversized DOCX body")
            with package.open(matches[0]) as stream:
                xml = stream.read(MAX_XML + 1)
        # Only UTF-8 is accepted. Reject declarations before XML parsing.
        xml = xml.decode("utf-8-sig")
        if len(xml) > MAX_XML or "\x00" in xml or "<!" in xml:
            raise ValueError("Unsupported DOCX XML declaration")
        root = ET.fromstring(xml)
        if root.tag != WORD + "document":
            raise ValueError("Invalid DOCX body")
        for paragraph in root.iter(WORD + "p"):
            content = "".join(node.text or "" for node in paragraph.iter(WORD + "t")).strip()
            style = paragraph.find(f"{WORD}pPr/{WORD}pStyle")
            if content:
                prefix = "# " if style is not None and style.get(WORD + "val", "").startswith("Heading") else ""
                yield prefix + content
    except (zipfile.BadZipFile, RuntimeError, ET.ParseError, NotImplementedError) as error:
        raise ValueError("Invalid DOCX document") from error


def pdf(raw):
    decoder, limiter = shutil.which("pdftotext"), shutil.which("prlimit")
    if not decoder or not limiter:
        raise ValueError("PDF ingestion requires local pdftotext and prlimit")
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run([limiter, "--as=268435456", "--fsize=1048576", "--",
                                     decoder, "-enc", "UTF-8", "-l", "101", "-", "-"],
                                    input=raw, stdout=output, stderr=subprocess.DEVNULL,
                                    timeout=8, check=False)
        except subprocess.TimeoutExpired:
            raise ValueError("PDF extraction timed out") from None
        if result.returncode:
            raise ValueError("PDF extraction failed")
        output.seek(0)
        pages = output.read(MAX_TEXT + 1)
    if len(pages) > MAX_TEXT:
        raise ValueError("Extracted document exceeds 512 KB")
    sections = pages.decode("utf-8").split("\f")
    if sections[-1] == "":
        sections.pop()
    if len(sections) > 100:
        raise ValueError("PDF exceeds 100 pages")
    return "\n".join(f"# Page {index}\n{page.strip()}" for index, page in enumerate(sections, 1)
                     if page.strip())


def finite_json_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


def extract(raw, extension):
    if extension == ".pdf":
        text = pdf(raw)
    elif extension == ".docx":
        parts, size = [], 0
        for paragraph in docx(raw):
            size += len(paragraph.encode("utf-8")) + 1
            if size > MAX_TEXT:
                raise ValueError("Extracted document exceeds 512 KB")
            parts.append(paragraph)
        text = "\n".join(parts)
    else:
        text = raw.decode("utf-8-sig")
        if extension == ".json":
            json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant,
                       parse_float=finite_json_float)
        if extension in {".html", ".htm"}:
            parser = VisibleHTML()
            parser.feed(text)
            parser.close()
            text = "".join(parser.parts)
    if len(text.encode("utf-8")) > MAX_TEXT:
        raise ValueError("Extracted document exceeds 512 KB")
    return text.replace("\r\n", "\n")
