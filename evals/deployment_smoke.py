"""Verify the built image against disposable TLS PostgreSQL. No provider calls."""
import asyncio
import os
import secrets
import subprocess
from time import sleep
from uuid import uuid4

from cryptography.fernet import Fernet
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine

from scripts.seed import seed

IMAGE = "twiggy-genie:phase7a"
ORIGIN = "https://frontend.example.test"
HOST = "api.example.test"


def docker(*args: str, env: dict | None = None) -> str:
    return subprocess.check_output(["docker", *args], text=True, env=env).strip()


def port(name: str, internal: str) -> int:
    return int(docker("port", name, internal + "/tcp").split(":")[-1])


def await_status(url: str, expected: int) -> None:
    for _ in range(60):
        try:
            if httpx.get(url, timeout=2, trust_env=False).status_code == expected:
                return
        except httpx.TransportError:
            pass
        sleep(.5)
    raise AssertionError(f"Readiness did not reach HTTP {expected}")


async def verify_mcp(base: str, token: str) -> None:
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token,"Host":HOST}, trust_env=False) as http:
        async with streamable_http_client(base+"/mcp",http_client=http) as (reader,writer,_):
            async with ClientSession(reader,writer) as session:
                await session.initialize()
                menu = await session.call_tool("get_menu",{"restaurant_id":"R001","limit":1})
                assert not menu.isError and menu.structuredContent["dishes"]


def main() -> None:
    ident = uuid4().hex[:10]
    network, pg, app = (f"genie-smoke-{kind}-{ident}" for kind in ("net","pg","api"))
    password = secrets.token_urlsafe(24)
    env = os.environ | {"POSTGRES_PASSWORD":password}
    docker("network","create",network)
    try:
        docker("run","--rm","-d","--name",pg,"--network",network,"-p","127.0.0.1::5432",
               "-e","POSTGRES_PASSWORD","--tmpfs","/var/lib/postgresql/data",
               "postgres:17","sh","-ec",
               "openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=smoke-db "
               "-keyout /tmp/genie.key -out /tmp/genie.crt >/dev/null 2>&1; "
               "chown postgres:postgres /tmp/genie.key; chmod 600 /tmp/genie.key; "
               "exec docker-entrypoint.sh postgres -c ssl=on "
               "-c ssl_cert_file=/tmp/genie.crt -c ssl_key_file=/tmp/genie.key",env=env)
        port_db = port(pg,"5432")
        target = create_engine(f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port_db}/postgres?sslmode=require",
                               hide_parameters=True)
        for _ in range(80):
            check=subprocess.run(["docker","exec",pg,"pg_isready","-h","127.0.0.1"],
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if check.returncode==0:
                break
            sleep(.5)
        else:
            raise AssertionError("Disposable PostgreSQL failed to start")
        settings = {
            "DATABASE_URL":f"postgresql://postgres:{password}@{pg}:5432/postgres",
            "TWIGGY_ENV":"production","DB_SSLMODE":"require","GENIE_STATE_KEY":Fernet.generate_key().decode(),
            "GEMINI_API_KEY":"smoke-disabled","GROQ_API_KEY":"smoke-disabled","GENIE_FALLBACK_PROVIDER":"groq",
            "WEB_ALLOWED_ORIGINS":ORIGIN,"MCP_ALLOWED_HOSTS":HOST,
        }
        flags = [arg for name in settings for arg in ("-e",name)]
        runtime = os.environ | settings

        def start():
            docker("run","--rm","-d","--name",app,"--network",network,"-p","127.0.0.1::8010",
                   *flags,IMAGE,env=runtime)
            return "http://127.0.0.1:"+str(port(app,"8010"))

        def migrate():
            docker("run","--rm","--network",network,*flags,IMAGE,"python","-m","scripts.migrate",env=runtime)

        base = start()
        await_status(base+"/ready",503)
        migrate()
        await_status(base+"/ready",200)
        assert seed(target)=={"restaurants":120,"dishes":3000}
        with httpx.Client(base_url=base,timeout=15,trust_env=False) as http:
            preflight={"Access-Control-Request-Method":"POST","Access-Control-Request-Headers":"authorization,content-type"}
            assert http.options("/api/conversations",headers=preflight | {"Origin":ORIGIN}).headers["access-control-allow-origin"]==ORIGIN
            assert http.options("/api/conversations",headers=preflight | {"Origin":"https://unexpected.example.test"}).status_code==400
            token=http.post("/api/eval/token",json={"city":"Bengaluru","diet":"veg","allergens":[],"budget":500}).raise_for_status().json()["token"]
            headers={"Authorization":"Bearer "+token}
            cid=http.post("/api/conversations",headers=headers).raise_for_status().json()["id"]
            assert http.patch("/api/profile",headers=headers,json={"budget":450}).raise_for_status().json()["budget"]==450
            r=http.post(f"/api/conversations/{cid}/messages",headers=headers,
                        json={"request_id":str(uuid4()),"preview_id":str(uuid4())}).raise_for_status()
            assert r.headers["content-type"].startswith("text/event-stream") and "event: done" in r.text
        asyncio.run(verify_mcp(base,token))
        migrate()
        assert seed(target)=={"restaurants":120,"dishes":3000}
        docker("stop",app)
        base = start()
        await_status(base+"/ready",200)
        with httpx.Client(base_url=base,timeout=10,trust_env=False) as http:
            assert http.get("/api/profile",headers=headers).raise_for_status().json()["budget"]==450
            assert len(http.get(f"/api/conversations/{cid}/messages",headers=headers).raise_for_status().json())==1
        assert docker("run","--rm","--entrypoint","sh",IMAGE,"-c",
                      'test "$(id -u)" = 10001 && test ! -e /app/.env && test ! -e /app/data && echo clean')=="clean"
        target.dispose()
        print("PASS: TLS PostgreSQL, readiness, CORS, SSE, authenticated MCP, repeated migration and seed, restart persistence")
    finally:
        subprocess.run(["docker","rm","-f",app,pg],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(["docker","network","rm",network],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


if __name__=="__main__":
    main()
