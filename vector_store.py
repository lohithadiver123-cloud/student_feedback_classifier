"""
vector_store.py
Handles FAISS index operations (IndexFlatIP for cosine similarity)
and vector-to-category/entity metadata mapping.
"""

import json
import os
import faiss
import numpy as np


INDEX_FILE = "faiss_index.bin"
METADATA_FILE = "vector_metadata.json"
VECTOR_DIMENSION = 384  # Matches sentence-transformers 'all-MiniLM-L6-v2'


def create_or_load_index(index_path: str = INDEX_FILE, dimension: int = VECTOR_DIMENSION) -> faiss.IndexFlatIP:
    """
    Loads an existing FAISS IndexFlatIP from disk, or creates a new one if not found.
    IndexFlatIP computes Inner Product (which equals Cosine Similarity when vectors are L2-normalized).
    """
    if os.path.exists(index_path):
        try:
            index = faiss.read_index(index_path)
            print(f"[FAISS] Loaded existing index from '{index_path}' with {index.ntotal} vectors.")
            return index
        except Exception as e:
            print(f"[FAISS Warning] Failed to read '{index_path}': {e}. Creating a new index.")

    index = faiss.IndexFlatIP(dimension)
    print(f"[FAISS] Initialized fresh IndexFlatIP with dimension {dimension}.")
    return index


def load_vector_metadata(metadata_path: str = METADATA_FILE) -> dict:
    """
    Loads metadata mapping vector index (e.g. "0", "1") to complaint & entity details.
    """
    if not os.path.exists(metadata_path):
        return {}

    try:
        with open(metadata_path, "r", encoding="utf-8") as f:
            metadata = json.load(f)
        # Vector text is not needed for matching. Remove legacy raw complaint text
        # from the in-memory metadata and persist the privacy cleanup.
        changed = False
        import data_clean
        for item in metadata.values():
            if not isinstance(item, dict):
                continue
            if "complaint_text" in item:
                item.pop("complaint_text", None)
                changed = True
            entity = str(item.get("entity_name") or "").strip()
            canonical = data_clean.canonicalize_entity_name(entity)
            if entity and canonical != entity:
                item["entity_name"] = canonical
                changed = True
        if changed:
            save_vector_metadata(metadata, metadata_path)
        return metadata
    except Exception as e:
        print(f"[FAISS Warning] Could not load metadata from '{metadata_path}': {e}. Starting fresh.")
        return {}


def save_vector_metadata(metadata: dict, metadata_path: str = METADATA_FILE) -> None:
    """Persists only the vector metadata (used when categories are merged/remapped)."""
    try:
        with open(metadata_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[FAISS Error] Failed to save vector metadata: {e}")


def remap_category_vectors(metadata: dict, source_category_id: str, target_category_id: str) -> int:
    """
    Points every vector of an absorbed (duplicate) category at the surviving category,
    so future FAISS hits resolve to a category that still exists in the registry.
    Returns the number of remapped vectors.
    """
    remapped = 0
    for meta in metadata.values():
        if str(meta.get("category_id", "")) == str(source_category_id):
            meta["category_id"] = target_category_id
            remapped += 1
    return remapped


def save_vector_store(
    index: faiss.IndexFlatIP,
    metadata: dict,
    index_path: str = INDEX_FILE,
    metadata_path: str = METADATA_FILE
) -> None:
    """
    Persists the FAISS binary index and metadata JSON to disk.
    """
    try:
        faiss.write_index(index, index_path)
        with open(metadata_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2, ensure_ascii=False)
        print(f"[FAISS] Saved index ({index.ntotal} vectors) to '{index_path}' and metadata to '{metadata_path}'.")
    except Exception as e:
        print(f"[FAISS Error] Failed to save vector store: {e}")


def add_complaint_vector(
    index: faiss.IndexFlatIP,
    metadata: dict,
    embedding: np.ndarray,
    category_id: str,
    room_number: str,
    complaint_text: str,
    entity_name: str = "General",
    target_type: str = "General"
) -> int:
    """
    Adds a single normalized embedding to FAISS and records its category, room, and entity mapping.
    Returns the vector_id assigned by FAISS.
    """
    if embedding.ndim == 1:
        embedding = np.expand_dims(embedding, axis=0)
    embedding = embedding.astype(np.float32)

    vector_id = index.ntotal
    index.add(embedding)

    metadata[str(vector_id)] = {
        "vector_id": vector_id,
        "category_id": category_id,
        "room_number": str(room_number).strip(),
        "entity_name": str(entity_name or "General").strip(),
        "target_type": str(target_type or "General").strip(),
        # Keep the index metadata limited to routing fields. Raw text belongs in
        # the complaint store, where role based access can be enforced.
    }

    return vector_id


def search_top_k_categories(
    index: faiss.IndexFlatIP,
    metadata: dict,
    query_embedding: np.ndarray,
    k: int = 15
) -> list[dict]:
    """
    Returns up to `k` distinct existing categories whose indexed complaints are closest
    to the query, best similarity first.

    Used to build a compact candidate list for LLM prompts instead of sending the whole
    category registry.
    """
    if index.ntotal == 0:
        return []

    if query_embedding.ndim == 1:
        query_embedding = np.expand_dims(query_embedding, axis=0)
    query_embedding = query_embedding.astype(np.float32)

    result_limit = max(int(k), 1)
    neighbours = min(result_limit * 5, index.ntotal)
    distances, indices = index.search(query_embedding, k=neighbours)

    best_by_category: dict[str, dict] = {}
    for similarity, vector_id in zip(distances[0], indices[0]):
        if vector_id < 0:
            continue
        meta = metadata.get(str(int(vector_id)), {})
        category_id = meta.get("category_id")
        if not category_id or category_id == "Unknown":
            continue

        similarity = float(similarity)
        existing = best_by_category.get(category_id)
        if existing is None or similarity > existing["similarity"]:
            best_by_category[category_id] = {
                "category_id": category_id,
                "similarity": similarity,
                "room_number": meta.get("room_number", "General"),
                "entity_name": meta.get("entity_name", "General"),
                "target_type": meta.get("target_type", "General"),
                "complaint_text": meta.get("complaint_text", "")
            }

    ranked = sorted(best_by_category.values(), key=lambda item: item["similarity"], reverse=True)
    return ranked[:result_limit]


def search_nearest_complaint(
    index: faiss.IndexFlatIP,
    metadata: dict,
    query_embedding: np.ndarray
) -> dict | None:
    """
    Searches the FAISS index for the single closest existing complaint.
    Returns vector_id, similarity, category_id, room_number, entity_name, target_type, complaint_text.
    """
    if index.ntotal == 0:
        return None

    if query_embedding.ndim == 1:
        query_embedding = np.expand_dims(query_embedding, axis=0)
    query_embedding = query_embedding.astype(np.float32)

    distances, indices = index.search(query_embedding, k=1)

    nearest_idx = int(indices[0][0])
    similarity_score = float(distances[0][0])
    meta = metadata.get(str(nearest_idx), {})

    return {
        "vector_id": nearest_idx,
        "similarity": similarity_score,
        "category_id": meta.get("category_id", "Unknown"),
        "room_number": meta.get("room_number", "Unknown"),
        "entity_name": meta.get("entity_name", "General"),
        "target_type": meta.get("target_type", "General"),
        "complaint_text": meta.get("complaint_text", "")
    }


def search_matches(
    index: faiss.IndexFlatIP,
    metadata: dict,
    query_embedding: np.ndarray,
    room_number: str,
    entity_name: str,
    threshold: float = 0.80,
    k: int = 5,
) -> dict | None:
    """Return the best hit that passes similarity, room, and entity gates together."""
    if index.ntotal == 0:
        return None
    if query_embedding.ndim == 1:
        query_embedding = np.expand_dims(query_embedding, axis=0)
    query_embedding = query_embedding.astype(np.float32)
    distances, indices = index.search(query_embedding, k=min(max(1, int(k)), index.ntotal))
    wanted_room = str(room_number or "General").strip().casefold()
    wanted_entity = str(entity_name or "General").strip().casefold()
    # With no location or entity anchor there is no safe deterministic fast-path
    # guard. Let the classifier compare issue types instead of merging by cosine alone.
    if wanted_room == "general" and wanted_entity == "general":
        return None
    for similarity, vector_id in zip(distances[0], indices[0]):
        if vector_id < 0 or float(similarity) < threshold:
            continue
        meta = metadata.get(str(int(vector_id)))
        if not meta:
            continue
        if str(meta.get("room_number") or "General").strip().casefold() != wanted_room:
            continue
        if str(meta.get("entity_name") or "General").strip().casefold() != wanted_entity:
            continue
        if meta.get("category_id") in (None, "", "Unknown"):
            continue
        return {
            "vector_id": int(vector_id),
            "similarity": float(similarity),
            "category_id": meta["category_id"],
            "room_number": meta.get("room_number"),
            "entity_name": meta.get("entity_name"),
            "target_type": meta.get("target_type"),
            "complaint_text": meta.get("complaint_text", ""),
        }
    return None


def category_similarity(
    index: faiss.IndexFlatIP,
    metadata: dict,
    query_embedding: np.ndarray,
    category_id: str,
    room_number: str | None = None,
    entity_name: str | None = None,
) -> float | None:
    """Return the best query similarity to stored examples for one category."""
    if index.ntotal == 0:
        return None
    if query_embedding.ndim == 1:
        query_embedding = query_embedding.reshape(1, -1)
    query = query_embedding[0].astype(np.float32)
    wanted_room = str(room_number).strip().casefold() if room_number is not None else None
    wanted_entity = str(entity_name).strip().casefold() if entity_name is not None else None
    best = None
    for key, meta in metadata.items():
        if not isinstance(meta, dict) or str(meta.get("category_id")) != str(category_id):
            continue
        if wanted_room is not None and str(meta.get("room_number") or "General").strip().casefold() != wanted_room:
            continue
        if wanted_entity is not None and str(meta.get("entity_name") or "General").strip().casefold() != wanted_entity:
            continue
        try:
            vector_id = int(meta.get("vector_id", key))
            if vector_id < 0 or vector_id >= index.ntotal:
                continue
            stored = index.reconstruct(vector_id).astype(np.float32)
            similarity = float(np.dot(query, stored))
            best = similarity if best is None else max(best, similarity)
        except (TypeError, ValueError, RuntimeError):
            continue
    return best
