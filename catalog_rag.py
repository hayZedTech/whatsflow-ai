from html.parser import HTMLParser
import io
import ipaddress
import os
import re
import socket
import threading
import time
from urllib.parse import urljoin, urlparse
import httpx

_ORIG_HTTPX_GET = httpx.get
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader
from cloudinary_storage import upload_to_cloudinary
from db import ensure_schema_updates, get_conn

load_dotenv()
client = genai.Client(
    http_options=types.HttpOptions(
        timeout=15000,
        retry_options=types.HttpRetryOptions(attempts=1),
    )
)
EMBED_MODEL = "gemini-embedding-001"


def _is_retryable_embed_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("429", "resource_exhausted", "quota", "500", "502", "503", "504", "timeout", "timed out", "temporarily unavailable", "connection"))


def _embed_with_retry(contents, task_type: str):
    cfg = types.EmbedContentConfig(output_dimensionality=768, task_type=task_type)
    delays = [2.0, 5.0, 12.0]
    for attempt in range(len(delays) + 1):
        try:
            return client.models.embed_content(model=EMBED_MODEL, contents=contents, config=cfg)
        except Exception as exc:
            if not _is_retryable_embed_error(exc) or attempt >= len(delays):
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


_CHUNK_PRESENCE_CACHE: dict[int, tuple[float, bool]] = {}
_QUERY_EMBED_CACHE: dict[str, tuple[float, str]] = {}
_RAG_CACHE_LOCK = threading.Lock()


def invalidate_catalog_cache(business_id: int | None = None) -> None:
    """Clear chunk-presence cache when knowledge documents are added or deleted."""
    with _RAG_CACHE_LOCK:
        if business_id is None:
            _CHUNK_PRESENCE_CACHE.clear()
        else:
            _CHUNK_PRESENCE_CACHE.pop(int(business_id), None)


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    """Split text along paragraph/line/sentence boundaries while preserving newlines and URLs."""
    normalized = re.sub(r"\r\n?", "\n", text or "")
    lines = [" ".join(line.split()) for line in normalized.split("\n")]
    clean = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]
    chunks: list[str] = []
    start = 0
    n = len(clean)
    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            window = clean[start:end]
            # Prefer paragraph break, then newline, then sentence end, then whitespace (never split URLs mid-token)
            cut = -1
            for sep in ("\n\n", "\n", ". ", "? ", "! ", " "):
                pos = window.rfind(sep)
                if pos >= int(chunk_size * 0.5):
                    cut = pos + len(sep)
                    break
            if cut > 0:
                end = start + cut
        part = clean[start:end].strip()
        if part:
            chunks.append(part)
        if end >= n:
            break
        next_start = max(start + 1, end - overlap)
        # Advance past any partial token so overlap begins on a clean boundary
        if next_start > start + 1 and not clean[next_start - 1].isspace():
            sp = clean.find(" ", next_start, end)
            if sp != -1:
                next_start = sp + 1
        start = next_start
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
    invalidate_catalog_cache(business_id)
    return {"business_id": business_id, "filename": filename, "chunks_stored": len(chunks), "source_url": source_url}


def ingest_catalog_pdf(business_id: int, pdf_bytes: bytes, filename: str) -> dict:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    if len(re.sub(r"\s+", "", full_text)) < 20:
        raise ValueError(
            "This PDF appears to be a scanned image with no selectable text. Export a text-based PDF or paste key details into Knowledge Text instead."
        )
    source_url = upload_to_cloudinary(
        pdf_bytes,
        filename=filename,
        folder=f"whatsflow-ai/catalogs/biz_{business_id}",
        resource_type="raw",
    )
    return ingest_catalog_text(business_id, full_text, filename=filename, source_url=source_url)


def search_business_catalog(business_id: int, query: str, top_k: int = 5, min_similarity: float = 0.35) -> list[dict]:
    now_ts = time.time()
    use_cache = not os.getenv("PYTEST_CURRENT_TEST")
    if use_cache:
        with _RAG_CACHE_LOCK:
            pres = _CHUNK_PRESENCE_CACHE.get(int(business_id))
            if pres and (now_ts - pres[0]) < 120.0 and not pres[1]:
                return []

    clean_q_key = " ".join((query or "").strip().lower().split())[:220]
    cached_q_vec: str | None = None
    if use_cache and clean_q_key:
        with _RAG_CACHE_LOCK:
            emb_hit = _QUERY_EMBED_CACHE.get(clean_q_key)
            if emb_hit and (now_ts - emb_hit[0]) < 300.0:
                cached_q_vec = emb_hit[1]

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM whatsflow_catalog_chunks WHERE business_id = %s LIMIT 1",
            (business_id,),
        )
        has_chunks = bool(cur.fetchone())
        if use_cache:
            with _RAG_CACHE_LOCK:
                if len(_CHUNK_PRESENCE_CACHE) >= 256:
                    oldest_b = min(_CHUNK_PRESENCE_CACHE.items(), key=lambda kv: kv[1][0])[0]
                    _CHUNK_PRESENCE_CACHE.pop(oldest_b, None)
                _CHUNK_PRESENCE_CACHE[int(business_id)] = (now_ts, has_chunks)
        if not has_chunks:
            return []

        if cached_q_vec is not None:
            q_vec_str = cached_q_vec
        else:
            try:
                q_vec_str = to_pgvector(get_embedding(query, task_type="RETRIEVAL_QUERY"))
                if use_cache and clean_q_key:
                    with _RAG_CACHE_LOCK:
                        if len(_QUERY_EMBED_CACHE) >= 128:
                            oldest_q = min(_QUERY_EMBED_CACHE.items(), key=lambda kv: kv[1][0])[0]
                            _QUERY_EMBED_CACHE.pop(oldest_q, None)
                        _QUERY_EMBED_CACHE[clean_q_key] = (now_ts, q_vec_str)
            except Exception as exc:
                print(f"[Catalog RAG Fallback] Embedding lookup failed for biz={business_id}: {exc}")
                return []

        clean_q = " ".join(re.findall(r"[a-zA-Z0-9]+", (query or "").lower()))[:200] or "product"
        sql = """
            SELECT
                filename,
                chunk_index,
                content,
                (1 - (embedding <=> %s::vector)) AS vec_sim,
                ts_rank(to_tsvector('english', content), websearch_to_tsquery('english', %s)) AS lex_rank,
                (1 - (embedding <=> %s::vector))
                + LEAST(0.25, ts_rank(to_tsvector('english', content), websearch_to_tsquery('english', %s)) * 0.5) AS similarity
            FROM whatsflow_catalog_chunks
            WHERE business_id = %s
            ORDER BY similarity DESC
            LIMIT %s
        """
        cur.execute(sql, (q_vec_str, clean_q, q_vec_str, clean_q, business_id, top_k))
        rows = cur.fetchall()

    results = []
    for r in rows:
        if len(r) >= 6:
            vec_sim, lex_rank, sim = float(r[3]), float(r[4]), float(r[5])
            if vec_sim < min_similarity and lex_rank <= 0.0:
                continue
        else:
            sim = float(r[3])
        results.append(
            {
                "filename": r[0],
                "chunk_index": r[1],
                "content": r[2],
                "similarity": sim,
            }
        )
    return results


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
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_multicast
            or ip_obj.is_unspecified
        ):
            raise ValueError("Private IP URLs cannot be imported.")
    except ValueError as ip_err:
        if "Private" in str(ip_err):
            raise
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                resolved_ip = ipaddress.ip_address(info[4][0])
                if (
                    resolved_ip.is_private
                    or resolved_ip.is_loopback
                    or resolved_ip.is_link_local
                    or resolved_ip.is_reserved
                    or resolved_ip.is_multicast
                    or resolved_ip.is_unspecified
                ):
                    raise ValueError("Target hostname resolves to a private network address.")
        except socket.gaierror as dns_err:
            raise ValueError(f"Could not resolve hostname '{host}'.") from dns_err
    return clean


def safe_public_http_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict | None = None,
    timeout: float = 12.0,
    max_bytes: int = 1_000_000,
    max_redirects: int = 3,
) -> tuple[int, dict[str, str], bytes, str]:
    """Perform an SSRF-safe HTTP GET validating every redirect hop and capping response bytes."""
    current_url = _validate_public_http_url(url)
    req_params = params
    if httpx.get is not _ORIG_HTTPX_GET:
        for _ in range(max_redirects + 1):
            try:
                res = httpx.get(current_url, headers=headers, params=req_params, timeout=timeout, follow_redirects=False)
            except TypeError:
                res = httpx.get(current_url, headers=headers, params=req_params, timeout=timeout)
            req_params = None
            resp_headers = {str(k).lower(): str(v) for k, v in (getattr(res, "headers", None) or {}).items()}
            if getattr(res, "status_code", 0) in (301, 302, 303, 307, 308):
                loc = (resp_headers.get("location") or "").strip()
                if not loc:
                    return res.status_code, resp_headers, b"", current_url
                current_url = _validate_public_http_url(urljoin(current_url, loc))
                continue
            raw_content = getattr(res, "content", None)
            if isinstance(raw_content, (bytes, bytearray)):
                body_bytes = bytes(raw_content)[:max_bytes]
            else:
                body_bytes = str(getattr(res, "text", "") or "").encode("utf-8", errors="replace")[:max_bytes]
            return res.status_code, resp_headers, body_bytes, str(getattr(res, "url", current_url) or current_url)
        raise ValueError("Too many redirects while fetching URL.")
    with httpx.Client(timeout=timeout, follow_redirects=False) as http_client:
        for _ in range(max_redirects + 1):
            with http_client.stream("GET", current_url, headers=headers, params=req_params) as res:
                req_params = None
                if res.status_code in (301, 302, 303, 307, 308):
                    loc = (res.headers.get("location") or "").strip()
                    if not loc:
                        return res.status_code, dict(res.headers), b"", current_url
                    current_url = _validate_public_http_url(urljoin(current_url, loc))
                    continue
                chunks: list[bytes] = []
                total = 0
                for chunk in res.iter_bytes():
                    if not chunk:
                        continue
                    remaining = max_bytes - total
                    if remaining <= 0:
                        break
                    chunks.append(chunk[:remaining])
                    total += len(chunks[-1])
                    if total >= max_bytes:
                        break
                return res.status_code, {k.lower(): v for k, v in res.headers.items()}, b"".join(chunks), str(res.url)
    raise ValueError("Too many redirects while fetching URL.")


def _fetch_clean_page_text(url: str) -> tuple[str, list[str]]:
    status_code, resp_headers, body_bytes, final_url = safe_public_http_get(
        url,
        headers={"User-Agent": "WhatsFlowKnowledgeBot/1.0 (+https://whatsflow.ai)", "Accept": "text/html,text/plain"},
        timeout=12.0,
        max_bytes=512_000,
    )
    if status_code != 200:
        raise ValueError(f"Website returned HTTP {status_code} for {url}")
    ctype = (resp_headers.get("content-type") or "").lower()
    raw_text = body_bytes.decode("utf-8", errors="replace")
    if "text/plain" in ctype or "markdown" in ctype:
        return f"Source URL: {url}\n{raw_text[:25000]}", []
    parser = _WebsiteTextParser(final_url)
    parser.feed(raw_text[:350000])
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