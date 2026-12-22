"""Isolated HTTP load runner. Default provider is deterministic and makes no Gemini calls."""
import argparse
import asyncio
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, perf_counter, sleep
from uuid import uuid4

from cryptography.fernet import Fernet
from dotenv import load_dotenv
import httpx
from sqlalchemy import text

from backend.tests.conftest import database
from backend.tests.test_mcp import connected
from scripts.seed import seed


async def deterministic(message, memory):
    from backend.app.agent.provider import Intent

    await asyncio.sleep(8 if message=="Hold overlap probe" else float(os.getenv("LOAD_MODEL_DELAY", ".75")))
    return Intent(action="cart"), {}


def serve():
    import uvicorn
    if os.environ["LOAD_PROVIDER"] == "deterministic":
        from backend.app.agent import provider
        provider.extract = deterministic
    from backend.app.main import app
    if path := os.getenv("LOAD_PROFILE_PATH"):
        from evals.load_profile import instrument
        instrument(app,Path(path))
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["LOAD_PORT"]),
                access_log=False, log_level="warning")


@contextmanager
def server(db, provider, profile_path=None):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    host=f"127.0.0.1:{port}"
    base="http://"+host
    env=os.environ | {"DATABASE_URL":db.url.render_as_string(hide_password=False),
                      "GENIE_STATE_KEY":Fernet.generate_key().decode(),
                      "GENIE_MCP_URL":base+"/mcp","MCP_ALLOWED_HOSTS":host,
                      "LOAD_PORT":str(port),"LOAD_PROVIDER":provider}
    if profile_path is not None:
        env["LOAD_PROFILE_PATH"] = str(profile_path.resolve())
    process=subprocess.Popen([sys.executable,"-m","evals.load","--serve"],env=env)
    try:
        for _ in range(100):
            try:
                if httpx.get(base+"/health",timeout=1,trust_env=False).is_success:
                    break
            except httpx.TransportError:
                pass
            if process.poll() is not None:
                raise RuntimeError("Load server exited")
            sleep(.1)
        else:
            raise RuntimeError("Load server did not start")
        yield base
    finally:
        process.terminate()
        process.wait(timeout=15)


async def setup(client, n):
    limiter=asyncio.Semaphore(5)
    async def user():
        async with limiter:
            response=await client.post("/api/eval/token",json={
                "diet":"veg","city":"Bengaluru","allergens":[],"budget":500})
            token=response.raise_for_status().json()["token"]
            headers={"Authorization":"Bearer "+token}
            cid=(await client.post("/api/conversations",headers=headers)).raise_for_status().json()["id"]
            return token,cid
    return await asyncio.gather(*(user() for _ in range(n)))


def db_sample(conn):
    return tuple(conn.execute(text("""
        SELECT count(*), count(*) FILTER (WHERE state='active'),
            count(*) FILTER (WHERE state='idle in transaction'), count(*) FILTER (WHERE wait_event_type='Lock')
        FROM pg_stat_activity WHERE datname=current_database()
          AND backend_type='client backend' AND pid<>pg_backend_pid()
    """)).one())


async def wave(client, db, base, users, kind, context, timings):
    samples=[]
    stop=asyncio.Event()
    async def monitor():
        with db.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            while not stop.is_set():
                samples.append(await asyncio.to_thread(db_sample,conn))
                await asyncio.sleep(.025)
    async def job(token,cid):
        start=monotonic()
        outcome="ok"
        request_id=str(uuid4())
        try:
            async with asyncio.timeout(80):
                if kind=="mcp":
                    stage=perf_counter()
                    async with connected(base,token,verify=context) as session:
                        if timings:
                            timings.record("mcp_client_initialize",stage)
                        stage=perf_counter()
                        result=await session.call_tool("get_menu",{"restaurant_id":"R001","limit":5})
                        if timings:
                            timings.record("mcp_menu_roundtrip",stage)
                        if result.isError or not result.structuredContent.get("dishes"):
                            outcome="mcp_error"
                else:
                    response=await client.post(f"/api/conversations/{cid}/messages",
                       headers={"Authorization":"Bearer "+token},json={"request_id":request_id,"text":"Show my cart"})
                    if not response.is_success:
                        outcome=str(response.status_code)
                    elif "event: error" in response.text or "event: done" not in response.text:
                        # Preserve only typed error codes from the stream.
                        error_line = next((block.splitlines()[1][6:] for block in response.text.split("\n\n")
                                           if block.startswith("event: error\n")), None)
                        outcome=json.loads(error_line).get("code","agent_error") if error_line else "missing_done"
        except Exception as exc:
            outcome=type(exc).__name__
        return (monotonic()-start)*1000,outcome,request_id
    sampler=asyncio.create_task(monitor())
    start=monotonic()
    try:
        results=await asyncio.gather(*(job(*u) for u in users))
        elapsed=monotonic()-start
    finally:
        stop.set()
        await sampler
    times=sorted(elapsed_ms for elapsed_ms,outcome,_ in results if outcome=="ok")
    errors={outcome:sum(code==outcome for _,code,_ in results) for _,outcome,_ in results if outcome!="ok"}
    failures=[]
    if kind=="chat":
        for (token,cid),(_,outcome,rid) in zip(users,results):
            if outcome in {"ok","503"}:
                continue
            response=await client.get(f"/api/conversations/{cid}/messages",
                                      headers={"Authorization":"Bearer "+token})
            if response.is_success:
                turn=next((t for t in response.json() if t["request_id"]==rid),None)
                if turn:
                    diagnostic=turn["metrics"].get("failure")
                    if diagnostic:
                        failures.append(diagnostic)
    return dict(concurrency=len(users),workload=kind,successful=len(times),errors=errors,failure_diagnostics=failures,
                error_rate=(len(users)-len(times))/len(users),throughput=len(times)/elapsed,
                p50_ms=times[math.ceil(.5*len(times))-1] if times else None,
                p95_ms=times[math.ceil(.95*len(times))-1] if times else None,
                db_peak=max(s[0] for s in samples),db_active_peak=max(s[1] for s in samples),
                db_idle_transaction_peak=max(s[2] for s in samples),db_lock_wait_peak=max(s[3] for s in samples))


async def probes(client, base, users, context):
    first,cid=users[0]
    other,_=users[1]
    h={"Authorization":"Bearer "+first}
    second=(await client.post("/api/conversations",headers=h)).raise_for_status().json()["id"]
    rid=str(uuid4())
    body={"request_id":rid,"text":"Hold overlap probe"}
    async with client.stream("POST",f"/api/conversations/{cid}/messages",headers=h,json=body) as stream:
        assert stream.is_success
        assert (await client.post(f"/api/conversations/{second}/messages",headers=h,
                json=body | {"request_id":str(uuid4())})).status_code==409
        await stream.aread()
    assert (await client.post(f"/api/conversations/{cid}/messages",headers=h,json=body)).status_code==409
    async with connected(base,first,verify=context) as a, connected(base,other,verify=context) as b:
        add,cart=await asyncio.gather(a.call_tool("add_to_cart",{"dish_id":"D0001","quantity":1}),
                                     b.call_tool("view_cart",{}))
        assert not add.isError and cart.structuredContent["items"]==[]
        preview=(await a.call_tool("preview_order",{})).structuredContent
        args={"confirmation_id":preview["confirmation_id"]}
        assert (await b.call_tool("place_order",args)).structuredContent["code"]=="CONFIRMATION_REQUIRED"
        outcomes=await asyncio.gather(a.call_tool("place_order",args),a.call_tool("place_order",args))
        assert sum(not result.isError for result in outcomes)==1
        winner=next(r.structuredContent for r in outcomes if not r.isError)
        assert next(r.structuredContent for r in outcomes if r.isError)["code"]=="CONFIRMATION_ALREADY_USED"
        assert (await b.call_tool("track_order",{"order_id":winner["order_id"]})).structuredContent["code"]=="ORDER_NOT_FOUND"
        assert len((await a.call_tool("list_orders",{})).structuredContent["orders"])==1
    return "passed"


async def run(base,db,args):
    rows=[]
    client_timings = None
    if args.profile:
        from evals.load_profile import Timings
        client_timings = Timings()
        client_timings.ssl()
    from backend.app.agent.transport import mcp_tls_context
    context = mcp_tls_context()
    async with httpx.AsyncClient(verify=context,base_url=base,timeout=75,trust_env=False,limits=httpx.Limits(max_connections=100)) as client:
        for n in args.users:
            users=await setup(client,n)
            for kind in ("mcp","chat"):
                row=await wave(client,db,base,users,kind,context,client_timings)
                rows.append(row)
                print(json.dumps(row),flush=True)
        result={"provider":args.provider,"waves":rows,"isolation_duplicate_overlap":"not run"}
        def save():
            args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
        if args.profile:
            result["client_profile"]=client_timings.summary()
        save()
        if args.provider=="deterministic":
            try:
                result["isolation_duplicate_overlap"]=await probes(client,base,users,context)
            except Exception:
                result["isolation_duplicate_overlap"]="failed"
                save()
                raise
        return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--profile",action="store_true")
    parser.add_argument("--serve",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--provider",choices=["deterministic","gemini"],default="deterministic")
    parser.add_argument("--users",type=int,nargs="+")
    parser.add_argument("--output",type=Path,default=Path("evals/load-local.json"))
    args=parser.parse_args()
    if args.serve:
        serve()
        return
    if args.provider=="gemini" and args.users is None:
        parser.error("Select explicit --users for the paid Gemini workload")
    args.users=args.users or [10,25,50]
    if any(not 2<=n<=50 for n in args.users):
        parser.error("Use 2 to 50 users per wave")
    load_dotenv()
    if args.provider=="gemini" and not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        parser.error("Gemini credentials are required")
    with contextmanager(database.__wrapped__)() as db:
        seed(db)
        profile_path = args.output.with_suffix(".server.json") if args.profile else None
        with server(db,args.provider,profile_path) as base:
            report=asyncio.run(run(base,db,args))
        if args.profile:
            from evals.load_profile import query_plans
            report["query_plans"]=query_plans(db)
    args.output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
