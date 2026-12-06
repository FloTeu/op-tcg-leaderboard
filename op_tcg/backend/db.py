from datetime import date, datetime, timedelta, timezone
from google.cloud import firestore
from op_tcg.backend.models.cards import OPTcgLanguage, CardCurrency
from op_tcg.backend.models.input import MetaFormatRegion

DEFAULT_WATCHLIST_TAG = "my collection"
DEFAULT_DECKLIST_WATCHLIST_TAG = "my decklists"

# Initialize Firestore
# Using a singleton pattern to avoid re-initializing the client
_db = None

def get_db():
    global _db
    if _db is None:
        # Check if running in a cloud function or local environment
        # Usually environment variables handle credentials
        try:
            _db = firestore.Client(database="op-leaderboard")
        except Exception as e:
            print(f"Warning: Firestore client initialization failed: {e}")
            return None
    return _db

def get_user(user_id: str):
    """
    Fetches user data efficiently.
    """
    db = get_db()
    if not db:
        return None

    doc = db.collection('users').document(user_id).get()
    if doc.exists:
        return doc.to_dict()
    return None

def update_user_login(user_info: dict):
    """
    Updates user login information in Firestore.
    """
    db = get_db()
    if not db:
        return

    user_id = user_info.get('sub')
    if not user_id:
        return

    user_ref = db.collection('users').document(user_id)

    data = {
        'id': user_id,
        'name': user_info.get('name'),
        'picture': user_info.get('picture'),
        'email': user_info.get('email'),
        'provider': user_info.get('provider'),
        'last_login': firestore.SERVER_TIMESTAMP,
    }

    existing_doc = user_ref.get()
    existing_data = existing_doc.to_dict() if existing_doc.exists else {}
    if not existing_data.get('created_at'):
        # New user → SERVER_TIMESTAMP; existing user without created_at → cold-start via last_login
        data['created_at'] = existing_data.get('last_login') or firestore.SERVER_TIMESTAMP

    user_ref.set(data, merge=True)


_ACTIVITY_RETENTION_DAYS = 90

def upsert_user_activity(user_id: str, page: str) -> None:
    """Record a page visit in the user's daily activity document.

    Creates one document per day under users/{user_id}/activity/{YYYY-MM-DD}.
    expire_at drives the Firestore TTL policy (90-day retention, no Cloud Function needed).
    """
    try:
        db = get_db()
        if not db:
            return

        today = date.today().isoformat()
        doc_ref = db.collection('users').document(user_id).collection('activity').document(today)

        doc = doc_ref.get()
        if doc.exists:
            doc_ref.update({
                'pages': firestore.ArrayUnion([page]),
                'page_views': firestore.Increment(1),
                'last_seen': firestore.SERVER_TIMESTAMP,
            })
        else:
            expire_at = datetime.now(timezone.utc) + timedelta(days=_ACTIVITY_RETENTION_DAYS)
            doc_ref.set({
                'date': today,
                'pages': [page],
                'page_views': 1,
                'first_seen': firestore.SERVER_TIMESTAMP,
                'last_seen': firestore.SERVER_TIMESTAMP,
                'expire_at': expire_at,
            })
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("Failed to record user activity: %s", e)


def add_to_watchlist(user_id: str, card_id: str, card_version: int = 0, language: OPTcgLanguage = OPTcgLanguage.EN, tags: list = None):
    """
    Adds a card to the user's watchlist efficiently.
    """
    db = get_db()
    if not db:
        return

    # Use a subcollection for scalable watchlist storage
    # avoids hitting document size limits if user tracks many cards
    watchlist_ref = db.collection('users').document(user_id).collection('watchlist')

    # Store minimal data, use composite key as document ID for uniqueness
    doc_id = f"{card_id}_{card_version}_{language}"
    watchlist_ref.document(doc_id).set({
        'card_id': card_id,
        'card_version': card_version,
        'language': language,
        'quantity': 1,
        'tags': tags if tags is not None else [DEFAULT_WATCHLIST_TAG],
        'added_at': firestore.SERVER_TIMESTAMP
    })

def update_watchlist_quantity(user_id: str, card_id: str, card_version: int = 0, language: OPTcgLanguage = OPTcgLanguage.EN, quantity: int = 1):
    """Updates the quantity of a card in the user's watchlist."""
    db = get_db()
    if not db:
        return
    doc_id = f"{card_id}_{card_version}_{language}"
    db.collection('users').document(user_id).collection('watchlist').document(doc_id).update(
        {'quantity': max(1, quantity)}
    )


def update_watchlist_tags(user_id: str, card_id: str, card_version: int = 0, language: OPTcgLanguage = OPTcgLanguage.EN, tags: list = None):
    """Updates the tags of an existing watchlist item."""
    db = get_db()
    if not db:
        return
    doc_id = f"{card_id}_{card_version}_{language}"
    db.collection('users').document(user_id).collection('watchlist').document(doc_id).update(
        {'tags': tags or [DEFAULT_WATCHLIST_TAG]}
    )

def update_watchlist_purchase_price(
    user_id: str,
    card_id: str,
    card_version: int = 0,
    language: OPTcgLanguage = OPTcgLanguage.EN,
    purchase_price: float | None = None,
):
    """Sets or clears the per-unit purchase price (cost basis) for a watchlist card."""
    db = get_db()
    if not db:
        return
    doc_id = f"{card_id}_{card_version}_{language}"
    db.collection('users').document(user_id).collection('watchlist').document(doc_id).update(
        {'purchase_price': purchase_price}
    )


def remove_from_watchlist(user_id: str, card_id: str, card_version: int  = 0, language: OPTcgLanguage = OPTcgLanguage.EN):
    """
    Removes a card from the user's watchlist.
    """
    db = get_db()
    if not db:
        return

    watchlist_ref = db.collection('users').document(user_id).collection('watchlist')
    doc_id = f"{card_id}_{card_version}_{language}"
    watchlist_ref.document(doc_id).delete()

def get_watchlist(user_id: str):
    """
    Retrieves the user's watchlist.
    """
    db = get_db()
    if not db:
        return []

    watchlist_ref = db.collection('users').document(user_id).collection('watchlist')
    # Use stream() for memory efficiency with large result sets
    docs = watchlist_ref.stream()

    return [doc.to_dict() for doc in docs]


def add_to_sealed_watchlist(user_id: str, product_id: str, marketplace: str = "cardmarket", quantity: int = 1, tags: list = None):
    """Adds a sealed product to the user's sealed watchlist."""
    db = get_db()
    if not db:
        return
    doc_id = f"{product_id}__{marketplace}"
    db.collection('users').document(user_id).collection('sealed_watchlist').document(doc_id).set({
        'product_id': product_id,
        'marketplace': marketplace,
        'quantity': max(1, quantity),
        'tags': tags if tags is not None else [DEFAULT_WATCHLIST_TAG],
        'added_at': firestore.SERVER_TIMESTAMP,
    })


def update_sealed_watchlist_tags(user_id: str, product_id: str, marketplace: str = "cardmarket", tags: list = None):
    """Updates the tags of a sealed watchlist item."""
    db = get_db()
    if not db:
        return
    doc_id = f"{product_id}__{marketplace}"
    db.collection('users').document(user_id).collection('sealed_watchlist').document(doc_id).update(
        {'tags': tags or [DEFAULT_WATCHLIST_TAG]}
    )


def update_sealed_watchlist_quantity(user_id: str, product_id: str, marketplace: str = "cardmarket", quantity: int = 1):
    """Updates the quantity of a sealed product in the user's sealed watchlist."""
    db = get_db()
    if not db:
        return
    doc_id = f"{product_id}__{marketplace}"
    db.collection('users').document(user_id).collection('sealed_watchlist').document(doc_id).update(
        {'quantity': max(1, quantity)}
    )


def update_sealed_watchlist_purchase_price(
    user_id: str,
    product_id: str,
    marketplace: str = "cardmarket",
    purchase_price: float | None = None,
):
    """Sets or clears the per-unit purchase price (cost basis) for a sealed watchlist product."""
    db = get_db()
    if not db:
        return
    doc_id = f"{product_id}__{marketplace}"
    db.collection('users').document(user_id).collection('sealed_watchlist').document(doc_id).update(
        {'purchase_price': purchase_price}
    )


def remove_from_sealed_watchlist(user_id: str, product_id: str, marketplace: str = "cardmarket"):
    """Removes a sealed product from the user's sealed watchlist."""
    db = get_db()
    if not db:
        return
    doc_id = f"{product_id}__{marketplace}"
    db.collection('users').document(user_id).collection('sealed_watchlist').document(doc_id).delete()


def rename_sealed_watchlist_product(db, old_product_id: str, new_product_id: str, marketplace: str = "cardmarket") -> int:
    """Move every user's sealed watchlist entry from *old_product_id* to *new_product_id*.

    Used when Cardmarket renames a product (its URL slug changes). If a user already
    watches the new id, the entries are merged: quantities added, tags combined, and the
    new entry's purchase price kept unless it has none. Returns the number of moved entries.
    """
    from google.api_core.exceptions import FailedPrecondition
    from google.cloud.firestore_v1.base_query import FieldFilter

    group = db.collection_group('sealed_watchlist')
    try:
        docs = list(group.where(filter=FieldFilter('product_id', '==', old_product_id)).stream())
    except FailedPrecondition:
        # Collection-group field index missing — renames are rare, so scanning is acceptable.
        docs = [d for d in group.stream() if (d.to_dict() or {}).get('product_id') == old_product_id]
    docs = [d for d in docs if (d.to_dict() or {}).get('marketplace', 'cardmarket') == marketplace]

    batch = db.batch()
    for i, doc in enumerate(docs):
        if i and i % 200 == 0:  # 2 writes per entry; Firestore caps a batch at 500 writes
            batch.commit()
            batch = db.batch()
        data = doc.to_dict()
        target_ref = doc.reference.parent.document(f"{new_product_id}__{marketplace}")
        target = target_ref.get()
        if target.exists:
            existing = target.to_dict()
            tags = list(dict.fromkeys((existing.get('tags') or []) + (data.get('tags') or [])))
            purchase_price = existing.get('purchase_price')
            if purchase_price is None:
                purchase_price = data.get('purchase_price')
            batch.update(target_ref, {
                'quantity': (existing.get('quantity') or 1) + (data.get('quantity') or 1),
                'tags': tags or [DEFAULT_WATCHLIST_TAG],
                'purchase_price': purchase_price,
            })
        else:
            batch.set(target_ref, {**data, 'product_id': new_product_id})
        batch.delete(doc.reference)
    if docs:
        batch.commit()
    return len(docs)


def get_sealed_watchlist(user_id: str) -> list[dict]:
    """Retrieves the user's sealed product watchlist."""
    db = get_db()
    if not db:
        return []
    docs = db.collection('users').document(user_id).collection('sealed_watchlist').stream()
    return [doc.to_dict() for doc in docs]


def get_user_settings(user_id: str) -> dict:
    """Retrieves persisted user settings, returns defaults if not set."""
    user = get_user(user_id)
    defaults = {"currency": CardCurrency.EURO.value, "region": MetaFormatRegion.ALL.value}
    if not user:
        return defaults
    return {**defaults, **user.get("settings", {})}


def update_user_settings(user_id: str, settings: dict):
    """Persists user settings (currency, region) in the user document."""
    db = get_db()
    if not db:
        return
    db.collection('users').document(user_id).set({"settings": settings}, merge=True)


def _decklist_doc_id(leader_id: str, tournament_id: str, player_id: str) -> str:
    """Build a safe Firestore document ID for a decklist watchlist entry."""
    import re
    raw = f"{leader_id}__{tournament_id}__{player_id}"
    # Firestore doc IDs must not contain '/' and must not be '..' or '.'.
    # Replace any character that isn't alphanumeric, dash, or underscore.
    return re.sub(r'[^a-zA-Z0-9\-_]', '_', raw)[:400]


def add_decklist_to_watchlist(user_id: str, leader_id: str, tournament_id: str, player_id: str,
                              meta_format: str = "", tags: list = None, tournament_timestamp=None,
                              decklist_id: str = None):
    """Adds a decklist to the user's decklist watchlist."""
    db = get_db()
    if not db:
        return
    ref = db.collection('users').document(user_id).collection('decklist_watchlist')
    doc_id = _decklist_doc_id(leader_id, tournament_id, player_id)
    doc = {
        'leader_id': leader_id,
        'tournament_id': tournament_id,
        'player_id': player_id,
        'meta_format': meta_format,
        'tags': tags if tags is not None else [DEFAULT_WATCHLIST_TAG],
        'added_at': firestore.SERVER_TIMESTAMP,
    }
    if tournament_timestamp is not None:
        doc['tournament_timestamp'] = tournament_timestamp
    if decklist_id is not None:
        doc['decklist_id'] = decklist_id
    ref.document(doc_id).set(doc)


def remove_decklist_from_watchlist(user_id: str, leader_id: str, tournament_id: str, player_id: str):
    """Removes a decklist from the user's decklist watchlist."""
    db = get_db()
    if not db:
        return
    doc_id = _decklist_doc_id(leader_id, tournament_id, player_id)
    db.collection('users').document(user_id).collection('decklist_watchlist').document(doc_id).delete()


def update_decklist_watchlist_tags(user_id: str, leader_id: str, tournament_id: str, player_id: str, tags: list = None):
    """Updates the tags of a decklist watchlist entry."""
    db = get_db()
    if not db:
        return
    doc_id = _decklist_doc_id(leader_id, tournament_id, player_id)
    db.collection('users').document(user_id).collection('decklist_watchlist').document(doc_id).update(
        {'tags': tags or [DEFAULT_WATCHLIST_TAG]}
    )


def get_decklist_watchlist(user_id: str) -> list[dict]:
    """Retrieves the user's decklist watchlist."""
    db = get_db()
    if not db:
        return []
    ref = db.collection('users').document(user_id).collection('decklist_watchlist')
    result = []
    for doc in ref.stream():
        d = doc.to_dict()
        d['id'] = doc.id
        result.append(d)
    return result


def create_custom_decklist(user_id: str, name: str, leader_id: str, decklist: dict,
                           meta_format: str = "", tags: list = None) -> str:
    """Creates a custom decklist. Returns the auto-generated Firestore doc ID."""
    db = get_db()
    if not db:
        return ""
    _, doc_ref = db.collection('users').document(user_id).collection('custom_decklists').add({
        'name': name,
        'leader_id': leader_id,
        'decklist': decklist,
        'meta_format': meta_format,
        'tags': tags if tags is not None else [DEFAULT_DECKLIST_WATCHLIST_TAG],
        'created_at': firestore.SERVER_TIMESTAMP,
        'updated_at': firestore.SERVER_TIMESTAMP,
    })
    return doc_ref.id


def get_custom_decklists(user_id: str) -> list[dict]:
    """Returns all custom decklists for a user; each dict includes 'id' (Firestore doc ID)."""
    db = get_db()
    if not db:
        return []
    result = []
    for doc in db.collection('users').document(user_id).collection('custom_decklists').stream():
        d = doc.to_dict()
        d['id'] = doc.id
        result.append(d)
    return result


def update_custom_decklist(user_id: str, custom_id: str, name: str = None, leader_id: str = None,
                           decklist: dict = None, meta_format: str = None, tags: list = None):
    """Updates fields of a custom decklist."""
    db = get_db()
    if not db:
        return
    data = {'updated_at': firestore.SERVER_TIMESTAMP}
    for field, val in [('name', name), ('leader_id', leader_id), ('decklist', decklist),
                       ('meta_format', meta_format), ('tags', tags)]:
        if val is not None:
            data[field] = val
    db.collection('users').document(user_id).collection('custom_decklists').document(custom_id).update(data)


def delete_custom_decklist(user_id: str, custom_id: str):
    """Deletes a custom decklist."""
    db = get_db()
    if not db:
        return
    db.collection('users').document(user_id).collection('custom_decklists').document(custom_id).delete()


def delete_user(user_id: str):
    """Deletes a user's watchlist subcollection and user document."""
    db = get_db()
    if not db:
        return
    # Delete all watchlist docs first (subcollections must be removed manually)
    watchlist_ref = db.collection('users').document(user_id).collection('watchlist')
    for doc in watchlist_ref.stream():
        doc.reference.delete()
    db.collection('users').document(user_id).delete()
