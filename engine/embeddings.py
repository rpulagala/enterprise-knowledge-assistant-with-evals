"""Embeddings from a small model that runs on this machine, so policy text goes to no extra vendor."""
from __future__ import annotations

from collections.abc import Iterable
from functools import cache

from fastembed import TextEmbedding
from loguru import logger

from engine.settings import ROOT

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"  # 384 dimensions, 67 MB, MIT license
CACHE = ROOT / ".local/models"


@cache
def _model(name: str) -> TextEmbedding:
    if CACHE.exists():
        # Once downloaded, never ask the network again. The library logs a missing model as an error, which it is not.
        logger.disable("fastembed")
        try:
            return TextEmbedding(name, cache_dir=str(CACHE), local_files_only=True)
        except Exception:  # noqa: S110 - the library raises several types when the model is not there yet
            pass
        finally:
            logger.enable("fastembed")
    return TextEmbedding(name, cache_dir=str(CACHE))


def embed(texts: Iterable[str], model: str = DEFAULT_MODEL) -> list[str]:
    """Vectors in the text form that pgvector reads."""
    return ["[" + ",".join(f"{x:.7g}" for x in vector) + "]" for vector in _model(model).embed(list(texts))]


def dimensions(model: str = DEFAULT_MODEL) -> int:
    """The number of values in each vector of this model."""
    return len(next(iter(_model(model).embed(["size"]))))


def embed_question(text: str, model: str = DEFAULT_MODEL) -> str:
    vector = next(iter(_model(model).query_embed(text)))
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"
