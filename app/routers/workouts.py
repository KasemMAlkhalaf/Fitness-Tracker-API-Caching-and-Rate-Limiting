from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime
from app.cache.redis_client import cache_get, cache_set, cache_delete, cache_delete_pattern, TTL_HISTORY, TTL_STATS

router = APIRouter()

class WorkoutCreate(BaseModel):
    user_id: int
    title: str
    duration_minutes: Optional[int] = None
    notes: Optional[str] = None
    date: Optional[datetime] = None

class WorkoutOut(BaseModel):
    id: int
    user_id: int
    title: str
    duration_minutes: Optional[int]
    notes: Optional[str]
    date: str
    exercise_ids: List[int] = []

class AddExerciseBody(BaseModel):
    exercise_id: int
    sets: int = 3
    reps: int = 10
    weight_kg: Optional[float] = None

class StatsOut(BaseModel):
    user_id: int
    period_start: str
    period_end: str
    total_workouts: int
    total_duration_minutes: int
    avg_duration_minutes: float
    most_frequent_exercise_id: Optional[int]
    exercise_counts: dict

_workouts: dict[int, dict] = {}
_next_id = 1

def _to_out(w: dict) -> WorkoutOut:
    return WorkoutOut(
        id=w["id"],
        user_id=w["user_id"],
        title=w["title"],
        duration_minutes=w.get("duration_minutes"),
        notes=w.get("notes"),
        date=w["date"],
        exercise_ids=w.get("exercise_ids", []),
    )

@router.post("/", response_model=WorkoutOut, status_code=201)
async def create_workout(body: WorkoutCreate):
    global _next_id
    w = {
        "id": _next_id,
        "user_id": body.user_id,
        "title": body.title,
        "duration_minutes": body.duration_minutes,
        "notes": body.notes,
        "date": (body.date or datetime.utcnow()).isoformat(),
        "exercise_ids": [],
    }
    _workouts[_next_id] = w
    _next_id += 1
    # Invalidate history and stats for this user
    await cache_delete_pattern(f"workouts:history:{body.user_id}:*")
    await cache_delete_pattern(f"workouts:stats:{body.user_id}:*")
    return _to_out(w)

@router.post("/{workout_id}/exercises", response_model=WorkoutOut)
async def add_exercise(workout_id: int, body: AddExerciseBody):
    if workout_id not in _workouts:
        raise HTTPException(404, "Workout not found")
    w = _workouts[workout_id]
    if body.exercise_id not in w["exercise_ids"]:
        w["exercise_ids"].append(body.exercise_id)
    # Invalidate history/stats
    await cache_delete_pattern(f"workouts:history:{w['user_id']}:*")
    await cache_delete_pattern(f"workouts:stats:{w['user_id']}:*")
    return _to_out(w)

@router.get("/history/{user_id}", response_model=List[WorkoutOut])
async def workout_history(
    user_id: int,
    limit: int = Query(20, le=100),
    offset: int = Query(0, ge=0),
):
    """
    Workout history for a user.
    Cache-Aside, TTL=2min — changes on new workouts/exercises.
    Paginated to avoid large payloads.
    """
    cache_key = f"workouts:history:{user_id}:{limit}:{offset}"
    cached = await cache_get(cache_key)
    if cached:
        return [WorkoutOut(**w) for w in cached]

    user_workouts = [w for w in _workouts.values() if w["user_id"] == user_id]
    user_workouts.sort(key=lambda x: x["date"], reverse=True)
    page = user_workouts[offset : offset + limit]

    await cache_set(cache_key, [_to_out(w).dict() for w in page], TTL_HISTORY)
    return [_to_out(w) for w in page]

@router.get("/stats/{user_id}", response_model=StatsOut)
async def workout_stats(
    user_id: int,
    date_from: str = Query(..., description="ISO date, e.g. 2024-01-01"),
    date_to: str = Query(..., description="ISO date, e.g. 2024-12-31"),
):
    """
    Aggregated workout statistics for a user over a period.
    This is the most computationally expensive endpoint.
    Cache-Aside, TTL=5min — acceptable staleness for analytics.
    Rate limited to 20 req/min per IP.
    """
    cache_key = f"workouts:stats:{user_id}:{date_from}:{date_to}"
    cached = await cache_get(cache_key)
    if cached:
        return StatsOut(**cached)

    try:
        dt_from = datetime.fromisoformat(date_from)
        dt_to = datetime.fromisoformat(date_to)
    except ValueError:
        raise HTTPException(400, "Invalid date format. Use ISO 8601.")

    user_workouts = [
        w for w in _workouts.values()
        if w["user_id"] == user_id
        and dt_from <= datetime.fromisoformat(w["date"]) <= dt_to
    ]

    total = len(user_workouts)
    total_dur = sum(w.get("duration_minutes") or 0 for w in user_workouts)
    exercise_counts: dict[int, int] = {}
    for w in user_workouts:
        for eid in w.get("exercise_ids", []):
            exercise_counts[eid] = exercise_counts.get(eid, 0) + 1

    most_frequent = max(exercise_counts, key=exercise_counts.get) if exercise_counts else None

    result = StatsOut(
        user_id=user_id,
        period_start=date_from,
        period_end=date_to,
        total_workouts=total,
        total_duration_minutes=total_dur,
        avg_duration_minutes=round(total_dur / total, 1) if total else 0,
        most_frequent_exercise_id=most_frequent,
        exercise_counts={str(k): v for k, v in exercise_counts.items()},
    )

    await cache_set(cache_key, result.dict(), TTL_STATS)
    return result
