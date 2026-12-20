import sys
from contextlib import asynccontextmanager

import sentry_sdk
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from server.config import settings
from server.database.backtest import backtest_db_setup
from server.database.laf import laf_db_setup
from server.database.mongo import mongo_setup, mongo_shutdown
from server.database.valkey import valkey_setup, valkey_shutdown
from server.routes.auth import router as AuthRouter
from server.routes.backtest import router as BacktestRouter
from server.routes.laf import router as LAFRouter
from server.routes.loanertech import router as LoanerTechRouter


def traces_sampler(sampling_context) -> float:
    transaction_name = sampling_context.get("transaction_context", {}).get("name")
    if transaction_name and any(
        transaction_name.endswith(route) for route in settings.EXCLUDED_ROUTES
    ):
        return 0.0
    return settings.SENTRY_TRACE_RATE


def profiles_sampler(sampling_context) -> float:
    transaction_name = sampling_context.get("transaction_context", {}).get("name")
    if transaction_name and any(
        transaction_name.endswith(route) for route in settings.EXCLUDED_ROUTES
    ):
        return 0.0
    return settings.SENTRY_PROFILE_RATE


if not ("pytest" in sys.modules or settings.TESTING):
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        traces_sampler=traces_sampler,
        profiles_sample_rate=settings.SENTRY_PROFILE_RATE,
        profiles_sampler=profiles_sampler,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # This runs during the startup phase
    await mongo_setup(app)
    await laf_db_setup(app)
    await backtest_db_setup(app)
    await valkey_setup(app)
    yield  # Application runs here
    # This runs during the shutdown phase
    await valkey_shutdown(app)
    await mongo_shutdown(app)


app = FastAPI(lifespan=lifespan, root_path=settings.ROOT_PATH)

# Add CORS middleware to FastAPI
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.ORIGINS],
    allow_credentials=True,
    allow_methods=["*"],  # Allow all HTTP methods (GET, POST, etc.)
    allow_headers=["*"],  # Allow all headers (authorization, etc.)
    expose_headers=["Content-Disposition"],
)


app.include_router(LoanerTechRouter, tags=["LoanerTech"], prefix="/loanertech")
app.include_router(BacktestRouter, tags=["Backtests"], prefix="")
app.include_router(LAFRouter, tags=["laf"], prefix="/laf")
app.include_router(AuthRouter, tags=["Auth"], prefix="")


@app.get("/", tags=["Root"], operation_id="read_root")
async def read_root() -> dict[str, str]:
    return {"message": "Welcome to the apoez backend!"}


@app.head("/", tags=["Root"], operation_id="read_root_head")
async def read_root_head() -> "Response":
    return Response(status_code=200)
