from dataclasses import dataclass

from embeddings.incident_embedding import IncidentEmbeddingService
from embeddings.vector_store import InMemoryVectorStore, VectorMatch
from models.incident import Incident


@dataclass
class IndexedIncident:
    """
    Metadata describing an incident stored in the vector index.
    """

    incident_id: str
    document: str


class IncidentVectorIndex:
    """
    Semantic index for historical incidents.

    Coordinates incident embedding generation and vector storage
    while keeping the incident domain model independent of the
    underlying vector-store implementation.
    """

    def __init__(
        self,
        embedding_service: IncidentEmbeddingService,
        vector_store: InMemoryVectorStore,
    ) -> None:
        self.embedding_service = embedding_service
        self.vector_store = vector_store

    def add_incident(
        self,
        incident: Incident,
    ) -> IndexedIncident:
        """
        Generate an embedding for an incident and store it.

        If the incident already exists, its vector and metadata are
        replaced with the latest incident representation.
        """

        embedded = self.embedding_service.embed_incident(
            incident
        )

        metadata = {
            "incident_id": embedded.incident_id,
            "document": embedded.document,
            **incident.metadata,
        }

        self.vector_store.add(
            record_id=embedded.incident_id,
            vector=embedded.vector,
            metadata=metadata,
        )

        return IndexedIncident(
            incident_id=embedded.incident_id,
            document=embedded.document,
        )

    def update_incident(
        self,
        incident: Incident,
    ) -> IndexedIncident:
        """
        Re-embed an existing incident using its latest state.

        The incident ID remains the stable vector-store key, so the
        previous representation is replaced rather than duplicated.
        """

        return self.add_incident(incident)

    def add_incidents(
        self,
        incidents: list[Incident],
    ) -> list[IndexedIncident]:
        """
        Generate embeddings and index multiple incidents.
        """

        if not incidents:
            return []

        embedded_incidents = (
            self.embedding_service.embed_incidents(
                incidents
            )
        )

        indexed: list[IndexedIncident] = []

        for incident, embedded in zip(incidents, embedded_incidents):
            metadata = {
                "incident_id": embedded.incident_id,
                "document": embedded.document,
                **incident.metadata,
            }

            self.vector_store.add(
                record_id=embedded.incident_id,
                vector=embedded.vector,
                metadata=metadata,
            )

            indexed.append(
                IndexedIncident(
                    incident_id=embedded.incident_id,
                    document=embedded.document,
                )
            )

        return indexed

    def search_similar(
        self,
        incident: Incident,
        top_k: int = 5,
        metadata_filter: dict | None = None,
    ) -> list[VectorMatch]:
        """
        Embed a query incident and retrieve similar historical incidents.

        The query incident itself is not automatically inserted into
        the index.
        """

        embedded = self.embedding_service.embed_incident(
            incident
        )

        if metadata_filter is not None and hasattr(self.vector_store, "search"):
            try:
                return self.vector_store.search(
                    query_vector=embedded.vector,
                    top_k=top_k,
                    metadata_filter=metadata_filter,
                )
            except TypeError:
                pass

        matches = self.vector_store.search(
            query_vector=embedded.vector,
            top_k=top_k if metadata_filter is None else max(top_k * 5, 25),
        )
        if metadata_filter:
            matches = [
                m
                for m in matches
                if all(m.metadata.get(k) == v for k, v in metadata_filter.items())
            ][:top_k]
        return matches

    def count(self) -> int:
        """Return the number of indexed incidents."""

        return self.vector_store.count()

    def clear(self) -> None:
        """Remove all indexed incidents."""

        self.vector_store.clear()