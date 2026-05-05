from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel
from typing import Optional, List
from app.cache.redis_client import cache_get, cache_set, cache_delete, cache_delete_pattern, TTL_USER

router = APIRouter()

# --- Schemas ---
class UserCreate(BaseModel):
    login: str
    first_name: str
    last_name: str
    email: Optional[str] = None

class UserOut(BaseModel):
    id: int
    login: str
    first_name: str
    last_name: str
    email: Optional[str]

# In-memory store (replace with SQLAlchemy session in production)
_users: dict[int, dict] = {}
_next_id = 1

def _to_out(u: dict) -> UserOut:
    return UserOut(**u)

# --- Endpoints ---

@router.post("/", response_model=UserOut, status_code=201)
async def create_user(body: UserCreate):
    """Create a new user. Invalidates user-list caches."""
    global _next_id
    for u in _users.values():
        if u["login"] == body.login:
            raise HTTPException(400, "Login already taken")
    user = {"id": _next_id, **body.dict()}
    _users[_next_id] = user
    _next_id += 1
    # Invalidate search caches since list changed
    await cache_delete_pattern("users:search:*")
    return _to_out(user)

@router.get("/login/{login}", response_model=UserOut)
async def get_user_by_login(login: str):
    """
    Find user by exact login.
    Cache-Aside strategy: TTL=10min (users rarely change login/name).
    """
    cache_key = f"users:login:{login}"
    cached = await cache_get(cache_key)
    if cached:
        return UserOut(**cached)

    user = next((u for u in _users.values() if u["login"] == login), None)
    if not user:
        raise HTTPException(404, "User not found")

    await cache_set(cache_key, user, TTL_USER)
    return _to_out(user)

@router.get("/search", response_model=List[UserOut])
async def search_users(
    first_name: Optional[str] = Query(None),
    last_name: Optional[str] = Query(None),
):
    """
    Search users by name mask (case-insensitive substring).
    Cache-Aside, TTL=10min. Invalidated on user creation/update.
    Search is a hot-path that can be slow on large datasets.
    """
    cache_key = f"users:search:{first_name or ''}:{last_name or ''}"
    cached = await cache_get(cache_key)
    if cached:
        return [UserOut(**u) for u in cached]

    results = list(_users.values())
    if first_name:
        results = [u for u in results if first_name.lower() in u["first_name"].lower()]
    if last_name:
        results = [u for u in results if last_name.lower() in u["last_name"].lower()]

    await cache_set(cache_key, results, TTL_USER)
    return [_to_out(u) for u in results]

@router.put("/{user_id}", response_model=UserOut)
async def update_user(user_id: int, body: UserCreate):
    """Update user and invalidate all related caches."""
    if user_id not in _users:
        raise HTTPException(404, "User not found")
    old_login = _users[user_id]["login"]
    _users[user_id] = {"id": user_id, **body.dict()}
    # Invalidate specific and search caches
    await cache_delete(f"users:login:{old_login}")
    await cache_delete(f"users:login:{body.login}")
    await cache_delete_pattern("users:search:*")
    return _to_out(_users[user_id])
