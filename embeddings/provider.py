from abc import ABC, abstractmethod
import hashlib
import math
from typing import Sequence


class EmbeddingProvider(ABC):
    """
    Abstract interface for generating semantic embeddings.

    The rest of SentinelOps depends on this interface rather than
    directly depending on a specific embedding model or provider.
    """

    model_name: str = "unknown"
    dimensions: int = 0

    @abstractmethod
    def embed(self, text: str) -> list[float]:
        """Generate an embedding for a single text input."""
        raise NotImplementedError

    @abstractmethod
    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """Generate embeddings for multiple text inputs."""
        raise NotImplementedError


class DeterministicHashEmbeddingProvider(EmbeddingProvider):
    """
    Lightweight deterministic embedding provider for fast local runs and tests.

    Produces normalized unit vectors of configurable dimension without network
    or heavy ML runtime dependencies.
    """

    def __init__(
        self,
        dimensions: int = 384,
        model_name: str = "deterministic-hash-v1",
    ) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        self.dimensions = dimensions
        self.model_name = model_name

    def embed(self, text: str) -> list[float]:
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        if not text.strip():
            raise ValueError("text must not be empty")

        tokens = [tok for tok in text.lower().split() if tok]
        vector = [0.0] * self.dimensions
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] % 2 == 0) else -1.0
            vector[idx] += sign

        # Add character trigram features for subword matching
        lowered = f" {text.lower()} "
        for i in range(max(0, len(lowered) - 2)):
            trigram = lowered[i : i + 3]
            digest = hashlib.sha256(trigram.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] % 2 == 0) else -1.0
            vector[idx] += 0.35 * sign

        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:
            return [0.0] * self.dimensions
        return [v / norm for v in vector]

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return [self.embed(text) for text in texts]


class SentenceTransformerProvider(EmbeddingProvider):
    """
    Local embedding provider backed by Sentence Transformers.

    Default model:
        all-MiniLM-L6-v2

    This model produces 384-dimensional embeddings.
    """

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
    ) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.model = SentenceTransformer(model_name)
        dim = self.model.get_sentence_embedding_dimension()
        self.dimensions = int(dim) if dim is not None else 384

    def embed(self, text: str) -> list[float]:
        """
        Generate an embedding for one text string.
        """

        if not isinstance(text, str):
            raise TypeError("text must be a string")

        if not text.strip():
            raise ValueError("text must not be empty")

        vector = self.model.encode(
            text,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )

        return vector.tolist()

    def embed_batch(
        self,
        texts: Sequence[str],
    ) -> list[list[float]]:
        """
        Generate normalized embeddings for multiple text strings.
        """

        if not texts:
            return []

        if any(not isinstance(text, str) for text in texts):
            raise TypeError("all texts must be strings")

        if any(not text.strip() for text in texts):
            raise ValueError("texts must not contain empty strings")

        vectors = self.model.encode(
            list(texts),
            convert_to_numpy=True,
            normalize_embeddings=True,
        )

        return vectors.tolist()