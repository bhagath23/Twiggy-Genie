"""Opt-in timing for a disposable load process. Records durations, never payloads."""
import asyncio
from collections import defaultdict
from functools import wraps
import json
import math
from pathlib import Path
from threading import Lock
from time import perf_counter

from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import Pool


class Timings:
    def __init__(self):
        self.samples = defaultdict(list)
        self.lock = Lock()

    def record(self, label, start):
        with self.lock:
            self.samples[label].append((perf_counter() - start) * 1000)

    def summary(self):
        with self.lock:
            samples = {key: sorted(values) for key, values in self.samples.items()}
        return {key: {"count": len(values), "p50_ms": round(values[math.ceil(.5*len(values))-1], 2),
                      "p95_ms": round(values[math.ceil(.95*len(values))-1], 2),
                      "max_ms": round(values[-1], 2), "total_ms": round(sum(values), 2)}
                for key, values in samples.items()}

    def sync(self, fn, label):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            start = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                self.record(label, start)
        return wrapped

    def async_(self, fn, label):
        @wraps(fn)
        async def wrapped(*args, **kwargs):
            start = perf_counter()
            try:
                return await fn(*args, **kwargs)
            finally:
                self.record(label, start)
        return wrapped

    def ssl(self):
        import httpx._transports.default as transport
        transport.create_ssl_context = self.sync(transport.create_ssl_context, "ssl_context")


def instrument(app, output: Path):
    from contextlib import asynccontextmanager
    from backend.app.mcp import transport

    stats = Timings()
    stats.ssl()
    Pool.connect = stats.sync(Pool.connect, "pool_acquire")
    transport.authenticate = stats.sync(transport.authenticate, "mcp_auth_worker")
    transport.StreamableHTTPSessionManager.handle_request = stats.async_(
        transport.StreamableHTTPSessionManager.handle_request, "sdk_http_dispatch")

    @event.listens_for(Pool, "connect")
    def connected(db, record):
        # An acquisition may include physical connect and health-check round trips.
        stats.record("physical_connections", perf_counter())

    @event.listens_for(Engine, "before_cursor_execute")
    def start_query(conn, cursor, statement, params, context, executemany):
        context.profile_started = perf_counter()

    @event.listens_for(Engine, "after_cursor_execute")
    def end_query(conn, cursor, statement, params, context, executemany):
        category = ("advisory_lock_sql" if "pg_try_advisory_lock" in statement else
                    "token_sql" if "FROM access_tokens" in statement else
                    "catalogue_sql" if "FROM dishes" in statement or "FROM restaurants" in statement else "other_sql")
        stats.record(category, context.profile_started)

    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            async def observe():
                last = 0.0
                while True:
                    start = perf_counter()
                    await asyncio.sleep(.025)
                    stats.record("event_loop_25ms_tick", start)
                    if perf_counter()-last>.5:
                        output.write_text(json.dumps(stats.summary(), indent=2), encoding="utf-8")
                        last = perf_counter()

            task = asyncio.create_task(observe())
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                output.write_text(json.dumps(stats.summary(), indent=2), encoding="utf-8")

    app.router.lifespan_context = lifespan


def query_plans(db) -> dict:
    """Summarize representative PostgreSQL plans without emitting predicates or IDs."""
    statements = {
        "bearer_lookup": """
            SELECT user_id FROM access_tokens
            WHERE digest = :digest AND expires_at > now()
        """,
        "single_restaurant_menu": """
            SELECT restaurants.*, dishes.* FROM restaurants
            JOIN dishes ON restaurants.id = dishes.restaurant_id
            WHERE restaurants.id = 'R001' AND restaurants.city = 'Bengaluru'
                AND restaurants.is_open AND restaurants.rating >= 0
                AND dishes.rating >= 0 AND dishes.spice_level BETWEEN 0 AND 5
                AND dishes.price BETWEEN 0 AND 500
        """,
    }

    def nodes(plan):
        yield {k: plan[k] for k in ("Node Type", "Relation Name", "Index Name", "Actual Rows") if k in plan}
        for child in plan.get("Plans", []):
            yield from nodes(child)

    with db.connect() as conn:
        result = {}
        for name, statement in statements.items():
            plan = conn.execute(text("EXPLAIN (ANALYZE, FORMAT JSON) " + statement),
                                {"digest": "0" * 64}).scalar_one()[0]
            result[name] = {"planning_ms": plan["Planning Time"], "execution_ms": plan["Execution Time"],
                            "nodes": list(nodes(plan["Plan"]))}
        return result
