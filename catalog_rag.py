from html.parser import HTMLParser
import io
import ipaddress
import os
import re
import socket
import time
from urllib.parse import urljoin, urlparse
import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader
from cloudinary_storage import upload_to_cloudinary
from db import ensure_schema_updates, get_conn

load_dotenv()
client = genai.Client()
EMBED_MODEL = "gemini-embedding-001"


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower()


def _embed_with_retry(contents, task_type: str):
    cfg = types.EmbedContentConfig(output_dimensionality=768, task_type=task_type)
    delays = [2.0, 5.0, 12.0]
    for attempt in range(len(delays) + 1):
        try:
            return client.models.embed_content(model=EMBED_MODEL, contents=contents, config=cfg)
        except Exception as exc:
            if not _is_rate_limit_error(exc) or attempt >= len(delays):
                raise
            time.sleep(delays[attempt])


def get_embedding(text: str, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
    res = _embed_with_retry(text, task_type=task_type)
    return res.embeddings[0].values


def get_embeddings_batch(texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
    if not texts:
        return []
    vectors: list[list[float]] = []
    batch_size = 40
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        res = _embed_with_retry(batch, task_type=task_type)
        vectors.extend(e.values for e in res.embeddings)
        if i + batch_size < len(texts):
            time.sleep(1.0)
    return vectors


def to_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(str(x) for x in vec) + "]"


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    clean = " ".join(text.split())
    chunks, start, step = [], 0, max(1, chunk_size - overlap)
    while start < len(clean):
        part = clean[start : start + chunk_size].strip()
        if part:
            chunks.append(part)
        start += step
    return chunks


def ingest_catalog_text(
    business_id: int,
    raw_text: str,
    filename: str = "catalog.txt",
    source_url: str | None = None,
) -> dict:
    ensure_schema_updates()
    if source_url is None and raw_text.strip():
        source_url = upload_to_cloudinary(
            raw_text.encode("utf-8"),
            filename=filename,
            folder=f"whatsflow-ai/catalogs/biz_{business_id}",
            resource_type="raw",
        )
    chunks = chunk_text(raw_text)
    vectors = get_embeddings_batch(chunks, task_type="RETRIEVAL_DOCUMENT")
    sql = """
        INSERT INTO whatsflow_catalog_chunks (business_id, filename, chunk_index, content, embedding, source_url)
        VALUES (%s, %s, %s, %s, %s::vector, %s)
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_catalog_chunks WHERE business_id = %s AND filename = %s",
            (business_id, filename),
        )
        for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
            cur.execute(sql, (business_id, filename, idx, chunk, to_pgvector(vec), source_url))
    return {"business_id": business_id, "filename": filename, "chunks_stored": len(chunks), "source_url": source_url}


def ingest_catalog_pdf(business_id: int, pdf_bytes: bytes, filename: str) -> dict:
    source_url = upload_to_cloudinary(
        pdf_bytes,
        filename=filename,
        folder=f"whatsflow-ai/catalogs/biz_{business_id}",
        resource_type="raw",
    )
    reader = PdfReader(io.BytesIO(pdf_bytes))
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return ingest_catalog_text(business_id, full_text, filename=filename, source_url=source_url)


def search_business_catalog(business_id: int, query: str, top_k: int = 5) -> list[dict]:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM whatsflow_catalog_chunks WHERE business_id = %s LIMIT 1",
            (business_id,),
        )
        if not cur.fetchone():
            return []

    q_vec_str = to_pgvector(get_embedding(query, task_type="RETRIEVAL_QUERY"))
    keywords = [w for w in re.findall(r"[a-zA-Z0-9]+", query.lower()) if len(w) > 2]
    or_tsquery = " | ".join(keywords) if keywords else "product"

    sql = """
        SELECT
            filename,
            chunk_index,
            content,
            (1 - (embedding <=> %s::vector))
            + CASE
                WHEN to_tsvector('english', content) @@ to_tsquery('english', %s) THEN 0.20
                ELSE 0.0
              END AS similarity
        FROM whatsflow_catalog_chunks
        WHERE business_id = %s
        ORDER BY similarity DESC
        LIMIT %s
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (q_vec_str, or_tsquery, business_id, top_k))
        rows = cur.fetchall()

    return [
        {
            "filename": r[0],
            "chunk_index": r[1],
            "content": r[2],
            "similarity": float(r[3]),
        }
        for r in rows
    ]


class _WebsiteTextParser(HTMLParser):
    """Lightweight HTML-to-text extractor that skips scripts/styles and collects key internal links."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
    _LINK_HINTS = ("about", "pricing", "plan", "faq", "help", "feature", "service", "contact", "product")

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.base_host = (urlparse(base_url).hostname or "").lower()
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self.meta_desc = ""
        self.parts: list[str] = []
        self.priority_links: list[str] = []
        self._seen_links: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if t == "title":
            self._in_title = True
        attr_map = {str(k).lower(): (v or "") for k, v in attrs}
        if t == "meta" and attr_map.get("name", "").lower() == "description" and attr_map.get("content"):
            self.meta_desc = attr_map["content"].strip()
        if t == "a" and attr_map.get("href"):
            href = attr_map["href"].strip()
            if href.startswith(("#", "mailto:", "tel:", "javascript:")):
                return
            full = urljoin(self.base_url, href).split("#", 1)[0]
            parsed = urlparse(full)
            if (
                parsed.scheme in ("http", "https")
                and (parsed.hostname or "").lower() == self.base_host
                and full.rstrip("/") != self.base_url.rstrip("/")
                and full not in self._seen_links
                and any(h in parsed.path.lower() for h in self._LINK_HINTS)
            ):
                self._seen_links.add(full)
                self.priority_links.append(full)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        clean = " ".join((data or "").split())
        if not clean:
            return
        if self._in_title and not self.title:
            self.title = clean
        else:
            self.parts.append(clean)


def _validate_public_http_url(raw_url: str) -> str:
    clean = (raw_url or "").strip()
    if not clean.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    parsed = urlparse(clean)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".local", ".internal")):
        raise ValueError("Private or local URLs cannot be imported.")
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            raise ValueError("Private IP URLs cannot be imported.")
    except ValueError as ip_err:
        if "Private" in str(ip_err):
            raise
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                resolved_ip = ipaddress.ip_address(info[4][0])
                if resolved_ip.is_private or resolved_ip.is_loopback or resolved_ip.is_link_local or resolved_ip.is_reserved:
                    raise ValueError("Target hostname resolves to a private network address.")
        except socket.gaierror as dns_err:
            raise ValueError(f"Could not resolve hostname '{host}'.") from dns_err
    return clean


def _fetch_clean_page_text(url: str) -> tuple[str, list[str]]:
    res = httpx.get(
        url,
        headers={"User-Agent": "WhatsFlowKnowledgeBot/1.0 (+https://whatsflow.ai)", "Accept": "text/html,text/plain"},
        follow_redirects=True,
        timeout=12.0,
    )
    if res.status_code != 200:
        raise ValueError(f"Website returned HTTP {res.status_code} for {url}")
    ctype = (res.headers.get("content-type") or "").lower()
    if "text/plain" in ctype or "markdown" in ctype:
        return f"Source URL: {url}\n{res.text[:25000]}", []
    parser = _WebsiteTextParser(str(res.url))
    parser.feed(res.text[:350000])
    sections = [f"Source URL: {url}"]
    if parser.title:
        sections.append(f"Title: {parser.title}")
    if parser.meta_desc:
        sections.append(f"Description: {parser.meta_desc}")
    body = " ".join(parser.parts)
    if body:
        sections.append(body[:25000])
    return "\n".join(sections), parser.priority_links


def ingest_catalog_url(
    business_id: int,
    url: str,
    follow_links: bool = True,
    max_pages: int = 3,
    filename: str | None = None,
) -> dict:
    clean_url = _validate_public_http_url(url)
    primary_text, sub_links = _fetch_clean_page_text(clean_url)
    all_sections = [primary_text]
    pages_fetched = [clean_url]
    if follow_links and max_pages > 1:
        for link in sub_links[: max_pages - 1]:
            try:
                sub_url = _validate_public_http_url(link)
                sub_text, _ = _fetch_clean_page_text(sub_url)
                if len(sub_text) > 120:
                    all_sections.append(sub_text)
                    pages_fetched.append(sub_url)
            except Exception:
                continue

    combined = "\n\n---\n\n".join(all_sections).strip()
    if len(combined) < 80:
        raise ValueError(
            "This page returned too little readable text (it may require JavaScript login). Paste key details as text or upload a PDF instead."
        )
    parsed = urlparse(clean_url)
    slug_path = re.sub(r"[^a-zA-Z0-9]+", "_", (parsed.path or "").strip("/")).strip("_")
    default_name = f"web_{(parsed.hostname or 'site').replace('.', '_')}{f'_{slug_path[:24]}' if slug_path else ''}.txt"
    clean_name = (filename or "").strip() or default_name
    out = ingest_catalog_text(business_id, combined, filename=clean_name, source_url=clean_url)
    out["pages_indexed"] = pages_fetched
    return out


if __name__ == "__main__":
    sample_catalog = """
    HayZed Gadgets Lagos Price List:
    - iPhone 15 Pro 256GB (UK Used, Mint): NGN 1,450,000 (In Stock)
    - AirPods Pro 2nd Gen (USB-C): NGN 320,000 (In Stock)
    - Oraimo Power Bank 20000mAh: NGN 45,000 (In Stock)
    - Delivery: Same-day delivery within Lagos costs NGN 5,000. Outside Lagos via DHL takes 2 to 3 days.
    - Store Location: Computer Village, Ikeja, Lagos. Open Mon to Sat, 9 AM to 6 PM.
    - Warranty: All gadgets come with a 6-month replacement warranty covering factory defects.
    """
    print("Ingested:", ingest_catalog_text(1, sample_catalog, "price_list.txt"))
    matches = search_business_catalog(1, "How much is iPhone 15 Pro and Lagos delivery?")
    for m in matches:
        print(f"[{m['similarity']:.3f}] {m['content'][:120]}...")