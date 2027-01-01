"""FastAPI entry point for a versioned mobile inventory."""

import os
import secrets
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Annotated

import apsw
from fastapi import Depends, FastAPI, Header, HTTPException, Path as RoutePath, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from .holds import HoldResponse, HoldStore, UnavailableNumber, UnknownNumber
from .search import InvalidCursor, SearchIndex, SearchPage, SearchRequest
from .turso import BackendUnavailable, TursoCatalog

security = HTTPBearer()


class Session(BaseModel):
    token: str


def session_token(auth: Annotated[HTTPAuthorizationCredentials, Depends(security)]):
    token = auth.credentials
    if len(token) != 64 or any(character not in "0123456789abcdef" for character in token):
        raise HTTPException(401, "Invalid demo session token",
                            headers={"WWW-Authenticate": "Bearer"})
    return token


def create_app(database: Path | None = None):
    path = Path(database or os.environ.get("MOBILE_SEARCH_DB", "data/demo.sqlite")).resolve()
    turso_url = os.environ.get("TURSO_DATABASE_URL", "").strip() if database is None else None
    cloud = TursoCatalog(
        Path(os.environ.get("MOBILE_SEARCH_INDEX")
             or Path(__file__).resolve().parent.parent / "catalog-index.sqlite").resolve(),
        turso_url, os.environ["TURSO_AUTH_TOKEN"].strip(),
    ) if turso_url else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if cloud is not None:
            try:
                yield
            finally:
                cloud.close()
            return
        if not path.is_file():
            raise RuntimeError(f"Inventory is missing at {path}. Run python -m backend.catalog first.")
        with ExitStack() as cleanup:
            app.state.index = SearchIndex(path)
            cleanup.callback(app.state.index.close)
            app.state.holds = HoldStore(path)
            cleanup.callback(app.state.holds.close)
            yield

    app = FastAPI(title="Mobile Number Search", version="1.0.0", lifespan=lifespan)
    if cloud is not None:
        app.state.index = cloud
        app.state.holds = cloud

    @app.middleware("http")
    async def disable_caching(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(apsw.BusyError)
    @app.exception_handler(apsw.LockedError)
    @app.exception_handler(BackendUnavailable)
    async def busy(_request: Request, _error: Exception):
        return JSONResponse(status_code=503, content={"detail": "Database busy; retry shortly"},
                            headers={"Retry-After": "1"})

    @app.get("/health")
    def health():
        if cloud is not None:
            cloud.verify()
            return {"status": "ok", "inventory_size": cloud.last_id, "storage": "turso"}
        return {"status": "ok", "inventory_size": app.state.index.last_id}

    @app.post("/search")
    def search(query: SearchRequest) -> SearchPage:
        try:
            return app.state.index.search(query)
        except InvalidCursor as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/sessions", status_code=201)
    def session() -> Session:
        return Session(token=secrets.token_hex(32))

    @app.post("/numbers/{number_id}/hold")
    async def hold(
        number_id: Annotated[int, RoutePath(ge=1, le=2**32 - 1)],
        token: Annotated[str, Depends(session_token)],
        request_key: Annotated[str, Header(
            alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$"
        )],
    ) -> HoldResponse:
        try:
            if cloud is not None:
                return await cloud.hold(number_id, token, request_key)
            return await run_in_threadpool(app.state.holds.hold, number_id, token, request_key)
        except UnknownNumber as error:
            raise HTTPException(404, "Unknown inventory number") from error
        except UnavailableNumber as error:
            raise HTTPException(409, "Number is no longer available") from error

    frontend = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if (frontend / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")

    return app


app = create_app()
