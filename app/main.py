from fastapi import FastAPI
from app.routers import users, exercises, workouts
from app.cache.redis_client import init_redis, close_redis
from app.middleware.rate_limit import RateLimitMiddleware

app = FastAPI(title="Fitness Tracker API", version="1.0.0",
              description="Фитнес-трекер с кешированием и rate limiting")

@app.on_event("startup")
async def startup():
    await init_redis()

@app.on_event("shutdown")
async def shutdown():
    await close_redis()

app.add_middleware(RateLimitMiddleware)

app.include_router(users.router, prefix="/api/v1/users", tags=["users"])
app.include_router(exercises.router, prefix="/api/v1/exercises", tags=["exercises"])
app.include_router(workouts.router, prefix="/api/v1/workouts", tags=["workouts"])

@app.get("/health")
async def health():
    return {"status": "ok"}
