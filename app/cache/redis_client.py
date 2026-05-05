import json
import redis.asyncio as aioredis
from typing import Optional, Any
import os

redis_client: Optional[aioredis.Redis] = None

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")

async def init_redis():
    global redis_client
    redis_client = await aioredis.from_url(REDIS_URL, decode_responses=True)

async def close_redis():
    if redis_client:
        await redis_client.close()

async def cache_get(key: str) -> Optional[Any]:
    if not redis_client:
        return None
    val = await redis_client.get(key)
    if val:
        return json.loads(val)
    return None

async def cache_set(key: str, value: Any, ttl: int = 300):
    if not redis_client:
        return
    await redis_client.setex(key, ttl, json.dumps(value))

async def cache_delete(key: str):
    if not redis_client:
        return
    await redis_client.delete(key)

async def cache_delete_pattern(pattern: str):
    if not redis_client:
        return
    keys = await redis_client.keys(pattern)
    if keys:
        await redis_client.delete(*keys)

# TTL constants (seconds)
TTL_USER = 600        # 10 min — users rarely change
TTL_EXERCISES = 3600  # 1 hour — exercise catalog very stable
TTL_STATS = 300       # 5 min — stats can be slightly stale
TTL_HISTORY = 120     # 2 min — workout history changes more often
