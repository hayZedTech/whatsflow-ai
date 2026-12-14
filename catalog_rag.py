import io
import os
import re
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader
from db import get_conn

load_dotenv()
client = genai.Client()
EMBED_MODEL = "gemini-embedding-001"


def get_embedding(text: str, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
    cfg = types.EmbedContentConfig(output_dimensionality=768, task_type=task_type)
    res = client.models.embed_content(model=EMBED_MODEL, contents=text, config=cfg)
    return res.embeddings[0].values


def get_embeddings_batch(texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT") -> list[list[float]]:
    if not texts:
        return []
    cfg = types.EmbedContentConfig(output_dimensionality=768, task_type=task_type)
    res = client.models.embed_content(model=EMBED_MODEL, contents=texts, config=cfg)
    return [e.values for e in res.embeddings]


def to_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(str(x) for x in vec) + "]"


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[str]:
    clean = " ".join(text.split())
    chunks, start, step = [], 0, max(1, chunk_size - overlap)
    while start < len(clean):
        part = clean[start : start + chunk_size].strip()
        if part:
            chunks.append(part)
        start += step
    return chunks


def ingest_catalog_text(business_id: int, raw_text: str, filename: str = "catalog.txt") -> dict:
    chunks = chunk_text(raw_text)
    vectors = get_embeddings_batch(chunks, task_type="RETRIEVAL_DOCUMENT")
    sql = """
        INSERT INTO whatsflow_catalog_chunks (business_id, filename, chunk_index, content, embedding)
        VALUES (%s, %s, %s, %s, %s::vector)
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_catalog_chunks WHERE business_id = %s AND filename = %s",
            (business_id, filename),
        )
        for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
            cur.execute(sql, (business_id, filename, idx, chunk, to_pgvector(vec)))
    return {"business_id": business_id, "filename": filename, "chunks_stored": len(chunks)}


def ingest_catalog_pdf(business_id: int, pdf_bytes: bytes, filename: str) -> dict:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return ingest_catalog_text(business_id, full_text, filename=filename)


def search_business_catalog(business_id: int, query: str, top_k: int = 5) -> list[dict]:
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