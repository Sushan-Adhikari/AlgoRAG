"""Pinned sentence-embedding encoder returning L2-normalized float32 vectors."""

from __future__ import annotations

import numpy as np


class Encoder:
    def __init__(self, model: str, revision: str, batch_size: int = 32):
        import torch
        from sentence_transformers import SentenceTransformer

        torch.manual_seed(0)
        self.model = SentenceTransformer(model, revision=revision, device="cpu")
        self.batch_size = batch_size
        self.dimension = self.model.get_sentence_embedding_dimension()

    def __call__(self, texts: list[str]) -> np.ndarray:
        vectors = self.model.encode(
            texts, batch_size=self.batch_size, convert_to_numpy=True,
            normalize_embeddings=True, show_progress_bar=False,
        )
        return vectors.astype(np.float32)
