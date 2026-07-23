import re
import unicodedata


def slugify(text: str) -> str:
    """Converte qualquer string em slug ASCII lowercase com underscores."""
    text = unicodedata.normalize("NFKD", text.lower().strip())
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")
