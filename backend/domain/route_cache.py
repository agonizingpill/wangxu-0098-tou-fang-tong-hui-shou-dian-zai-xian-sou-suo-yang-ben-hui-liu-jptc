"""Cache primary responses by catalog generation and exact request window."""

from datetime import timezone
from hashlib import sha256
import json

from redis import Redis

from core.config import PROJECT_ID, REDIS_URL

cache = Redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=0.35, socket_timeout=0.35)


def primary_results(conn, query, compute):
    generation = conn.execute("SELECT count(*) AS total FROM drop_revisions").fetchone()["total"]
    payload = query.model_dump(mode="json")
    payload["event_at"] = query.event_at.astimezone(timezone.utc).isoformat()
    material = json.dumps([generation, payload], sort_keys=True).encode()
    key = f"{PROJECT_ID}:drop-search:{sha256(material).hexdigest()}"
    cached = cache.get(key)
    if cached is not None:
        return json.loads(cached), "cache_hit"
    selected = compute()
    cache.set(key, json.dumps(selected, ensure_ascii=False), ex=45)
    return selected, "cache_miss"
