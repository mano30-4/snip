import redis.asyncio as redis

from pathlib import Path
from uuid import uuid4
from fastapi import Request,HTTPException

r = redis.Redis(host = "localhost",port = 6379)

with Path(__file__).with_name("rate_limit.lua").open() as file:
    script = r.register_script(file.read())

def rate_limit(limit:int,seconds:int):

    async def check(request : Request):

        ip = request.client.host if request.client else "unknown"
        route=request.scope["route"].path

        key = f"rate:{request.method}:{route}:ip:{ip}"

        allowed = await script (
            keys=[key],
            args=[limit,seconds,uuid4().hex]
        )
        if not allowed:
            raise HTTPException(
                status_code=429,detail="too many requests"
            )

    return check
