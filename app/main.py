import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import Base, engine
from app.routes import analyses, email_connections, internal

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    # PoC: create tables directly. A real deployment would use Alembic migrations.
    Base.metadata.create_all(engine)
    yield


app = FastAPI(title="PackIntel Competitive Analysis", version="0.1.0", lifespan=lifespan)
app.include_router(analyses.router)
app.include_router(email_connections.router)
app.include_router(internal.router)


@app.get("/health", include_in_schema=False)
def health() -> dict:
    return {"status": "ok"}
