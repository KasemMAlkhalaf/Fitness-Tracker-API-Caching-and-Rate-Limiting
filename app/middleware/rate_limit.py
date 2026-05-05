"""
Rate limiting middleware using Sliding Window Counter algorithm.
Combines Fixed Window accuracy improvement with low memory usage.
"""
import time
import math
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from app.cache.redis_client import redis_client

# Rate limit config per endpoint prefix
RATE_LIMITS = {
    "/api/v1/users/search": {"limit": 30, "window": 60},   # search is expensive
    "/api/v1/workouts/stats": {"limit": 20, "window": 60},  # stats query is heavy
    "/api/v1/users": {"limit": 60, "window": 60},
    "/api/v1/exercises": {"limit": 100, "window": 60},
    "/api/v1/workouts": {"limit": 60, "window": 60},
    "default": {"limit": 120, "window": 60},
}

def get_limit_config(path: str) -> dict:
    for prefix, config in RATE_LIMITS.items():
        if prefix != "default" and path.startswith(prefix):
            return config
    return RATE_LIMITS["default"]

async def sliding_window_check(key: str, limit: int, window: int) -> tuple[bool, int, int]:
    """
    Sliding Window Counter: blends current and previous window counts.
    Returns (allowed, remaining, reset_at).
    """
    if not redis_client:
        return True, limit, int(time.time()) + window

    now = time.time()
    current_window = math.floor(now / window)
    prev_window = current_window - 1
    elapsed_in_window = now - (current_window * window)
    weight = 1 - (elapsed_in_window / window)

    cur_key = f"{key}:{current_window}"
    prev_key = f"{key}:{prev_window}"

    pipe = redis_client.pipeline()
    pipe.get(prev_key)
    pipe.get(cur_key)
    results = await pipe.execute()

    prev_count = int(results[0] or 0)
    cur_count = int(results[1] or 0)

    # Weighted estimate of requests in sliding window
    estimated = prev_count * weight + cur_count

    if estimated >= limit:
        reset_at = int((current_window + 1) * window)
        return False, 0, reset_at

    # Increment current window counter
    pipe = redis_client.pipeline()
    pipe.incr(cur_key)
    pipe.expire(cur_key, window * 2)
    await pipe.execute()

    remaining = max(0, int(limit - estimated - 1))
    reset_at = int((current_window + 1) * window)
    return True, remaining, reset_at

class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Skip health check
        if request.url.path == "/health":
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        path = request.url.path
        config = get_limit_config(path)
        limit = config["limit"]
        window = config["window"]

        rate_key = f"rl:{client_ip}:{path.split('/')[3] if len(path.split('/')) > 3 else 'root'}"

        allowed, remaining, reset_at = await sliding_window_check(rate_key, limit, window)

        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error": "Too Many Requests",
                    "message": f"Rate limit exceeded. Max {limit} requests per {window}s.",
                    "retry_after": reset_at - int(time.time()),
                },
                headers={
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset_at),
                    "Retry-After": str(reset_at - int(time.time())),
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Reset"] = str(reset_at)
        return response
