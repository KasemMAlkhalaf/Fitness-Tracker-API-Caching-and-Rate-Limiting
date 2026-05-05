from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, List
from app.cache.redis_client import cache_get, cache_set, cache_delete, TTL_EXERCISES

router = APIRouter()

class ExerciseCreate(BaseModel):
    name: str
    description: Optional[str] = None
    muscle_group: Optional[str] = None

class ExerciseOut(BaseModel):
    id: int
    name: str
    description: Optional[str]
    muscle_group: Optional[str]

_exercises: dict[int, dict] = {}
_next_id = 1

EXERCISE_LIST_KEY = "exercises:list"

@router.post("/", response_model=ExerciseOut, status_code=201)
async def create_exercise(body: ExerciseCreate):
    """Create exercise and invalidate the list cache."""
    global _next_id
    for e in _exercises.values():
        if e["name"].lower() == body.name.lower():
            raise HTTPException(400, "Exercise already exists")
    ex = {"id": _next_id, **body.dict()}
    _exercises[_next_id] = ex
    _next_id += 1
    # Invalidate cached list — Write-Invalidate pattern
    await cache_delete(EXERCISE_LIST_KEY)
    return ExerciseOut(**ex)

@router.get("/", response_model=List[ExerciseOut])
async def list_exercises():
    """
    Get all exercises.
    Read-Through cache with TTL=1h — exercise catalog is essentially static.
    High cache hit rate expected after warm-up.
    """
    cached = await cache_get(EXERCISE_LIST_KEY)
    if cached:
        return [ExerciseOut(**e) for e in cached]

    exercises = list(_exercises.values())
    await cache_set(EXERCISE_LIST_KEY, exercises, TTL_EXERCISES)
    return [ExerciseOut(**e) for e in exercises]

@router.get("/{exercise_id}", response_model=ExerciseOut)
async def get_exercise(exercise_id: int):
    cache_key = f"exercises:{exercise_id}"
    cached = await cache_get(cache_key)
    if cached:
        return ExerciseOut(**cached)

    ex = _exercises.get(exercise_id)
    if not ex:
        raise HTTPException(404, "Exercise not found")

    await cache_set(cache_key, ex, TTL_EXERCISES)
    return ExerciseOut(**ex)
