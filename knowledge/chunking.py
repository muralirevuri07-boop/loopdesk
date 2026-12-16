import re


def chunk_text(text: str, max_chars: int = 800, overlap: int = 100) -> list[str]:
    """Pack paragraphs into <= max_chars chunks; hard-split oversized paragraphs with overlap."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            step = max_chars - overlap
            chunks.extend(para[i : i + max_chars] for i in range(0, len(para), step))
            continue
        if buf and len(buf) + len(para) + 2 > max_chars:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
    if buf:
        chunks.append(buf)
    return chunks
