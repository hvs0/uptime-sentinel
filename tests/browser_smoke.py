"""Optional real Chromium + Uvicorn browser smoke; HTTP probes are synthetic only."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "synthetic-browser-owner-token-only"
FIXTURE = """
import uvicorn
from app import poller, config
from app.main import app
from app.checker import CheckResult
async def fake(url, timeout):
    assert url == 'https://fixture.example.com/health'
    return CheckResult(True,200,17.5,None)
poller.check_public_url=fake
# Synthetic, process-local test endpoint, never part of the product.
@app.post("/fixture-revoke")
def revoke():
    config.ADMIN_TOKEN="synthetic-rotated-owner-token-only"
    return {"revoked": True}
@app.post("/fixture-disable")
def disable():
    config.ADMIN_TOKEN=""
    return {"disabled": True}
uvicorn.run('app.main:app',host='127.0.0.1',port=int(__import__('os').environ['FIXTURE_PORT']),log_level='warning')
"""

def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]

def start(db, disabled=False):
    p=port()
    env={**os.environ,"DATABASE_URL":f"sqlite:///{db}","SENTINEL_ADMIN_TOKEN":TOKEN,
         "SENTINEL_PUBLIC_READ":"0","SENTINEL_PUBLIC_METRICS":"0","SENTINEL_POLL_SECONDS":"1",
         "SENTINEL_DISABLE_POLLER":"1" if disabled else "0","FIXTURE_PORT":str(p)}
    python=os.environ.get("SENTINEL_TEST_PYTHON",sys.executable)
    script=FIXTURE if not disabled else "import uvicorn,os;uvicorn.run('app.main:app',host='127.0.0.1',port=int(os.environ['FIXTURE_PORT']),log_level='warning')"
    proc=subprocess.Popen([python,"-c",script],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    base=f"http://127.0.0.1:{p}"
    try:
        for _ in range(100):
            if proc.poll() is not None: raise RuntimeError("Uvicorn exited before health check")
            try:
                with urllib.request.urlopen(base+"/api/health",timeout=.2) as result:
                    if json.load(result)=={"status":"ok"}: return proc,base
            except OSError: time.sleep(.05)
        raise RuntimeError("Uvicorn did not become ready")
    except Exception:
        stop(proc);raise

def stop(proc):
    proc.terminate()
    try: proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill();proc.wait(timeout=5)

def get_json(base,path):
    req=urllib.request.Request(base+path,headers={"Authorization":"Bearer "+TOKEN})
    with urllib.request.urlopen(req,timeout=5) as r:return json.load(r)

def main():
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as play:
        db=Path(temp)/"fixture.sqlite"
        proc,base=start(db)
        browser=play.chromium.launch(executable_path=os.environ.get("REPOFLOW_CHROMIUM") or None,args=["--no-sandbox"])
        try:
            page=browser.new_page(viewport={"width":320,"height":900})
            page.goto(base)
            expect(page.get_by_text("Owner token required.")).to_be_visible()
            expect(page.get_by_role("button",name="Add target")).to_be_disabled()
            page.locator("#token").fill(TOKEN);page.get_by_role("button",name="Connect",exact=True).click()
            expect(page.get_by_role("button",name="Add target")).to_be_enabled()
            page.locator("#name").fill("Synthetic service")
            page.locator("#url").fill("https://fixture.example.com/health")
            page.get_by_role("button",name="Add target").click()
            expect(page.get_by_role("heading",name="Synthetic service")).to_be_visible()
            # Trigger real dashboard refresh after persisted synthetic probe, then inspect actual API.
            for _ in range(100):
                rows=get_json(base,"/api/summary")
                if rows and rows[0]["sample_count"]:break
                time.sleep(.05)
            assert rows[0]["sample_count"]==1 and rows[0]["up"] is True
            page.get_by_role("button",name="Refresh",exact=True).click()
            expect(page.locator(".target-card .pill.up")).to_have_text("Up")
            for width in (320,390,768,1440):
                page.set_viewport_size({"width":width,"height":900})
                assert page.evaluate("document.documentElement.scrollWidth===innerWidth")
            page.get_by_role("button",name="Check history").click()
            expect(page.get_by_text("HTTP 200",exact=True)).to_be_visible()
            page.get_by_role("button",name="Close",exact=True).click()
            # Hold a real authorized history response, then revoke the synthetic owner token.
            delayed=[]
            def delay_history(route):
                delayed.append((route,route.fetch()))
            page.route("**/api/targets/*/checks?limit=50",delay_history)
            page.get_by_role("button",name="Check history").click()
            for _ in range(50):
                if delayed:break
                page.wait_for_timeout(20)
            assert delayed, "fixture must obtain an actual pre-revocation reply"
            assert page.locator("#history-title").inner_text()=="Synthetic service · checks"
            with urllib.request.urlopen(urllib.request.Request(base+"/fixture-revoke",method="POST"),timeout=5) as reply:
                assert json.load(reply)["revoked"]
            page.evaluate("refresh()")
            expect(page.get_by_text("Owner token required.")).to_be_visible()
            expect(page.locator("#history")).not_to_be_visible()
            expect(page.locator("#history-title")).to_have_text("Check history")
            expect(page.locator("#history-note")).to_have_text("")
            expect(page.locator("#history-rows")).to_have_text("")
            for route,response in delayed:route.fulfill(response=response)
            page.wait_for_timeout(150)
            expect(page.locator("#history-title")).to_have_text("Check history")
            expect(page.locator("#history-rows")).to_have_text("")
            expect(page.get_by_role("button",name="Add target")).to_be_disabled()
            assert page.evaluate("auth")=="" and page.evaluate("ownerVerified") is False
            page.unroute("**/api/targets/*/checks?limit=50")
            page.locator("#token").fill("synthetic-rotated-owner-token-only")
            page.get_by_role("button",name="Connect",exact=True).click()
            expect(page.get_by_role("heading",name="Synthetic service")).to_be_visible()
            page.get_by_role("button",name="Check history").click()
            expect(page.get_by_text("HTTP 200",exact=True)).to_be_visible()
            with urllib.request.urlopen(urllib.request.Request(base+"/fixture-disable",method="POST"),timeout=5) as reply:
                assert json.load(reply)["disabled"]
            page.evaluate("refresh()")
            expect(page.get_by_text("Target management is disabled until the owner configures a token.")).to_be_visible()
            expect(page.locator("#history")).not_to_be_visible()
            expect(page.locator("#history-title")).to_have_text("Check history")
            expect(page.locator("#history-note")).to_have_text("")
            expect(page.locator("#history-rows")).to_have_text("")
            page.get_by_role("button",name="Clear token").click()
            expect(page.get_by_text("Target management is disabled until the owner configures a token.")).to_be_visible()
            expect(page.get_by_role("heading",name="Synthetic service")).to_have_count(0)
            page.close()
        finally:
            browser.close();stop(proc)
        proc,base=start(db,disabled=True)
        try:
            rows=get_json(base,"/api/summary")
            assert len(rows)==1 and rows[0]["sample_count"]==1
            req=urllib.request.Request(base+"/metrics",headers={"Authorization":"Bearer "+TOKEN})
            with urllib.request.urlopen(req,timeout=5) as response:
                body=response.read().decode()
            assert f'sentinel_target_up{{target="{rows[0]["id"]}"}} 1.0' in body
            req=urllib.request.Request(base+f'/api/targets/{rows[0]["id"]}',method="DELETE",headers={"Authorization":"Bearer "+TOKEN})
            with urllib.request.urlopen(req,timeout=5) as response: assert response.status==204
            assert get_json(base,"/api/summary")==[]
        finally:stop(proc)
    print("PASS: 320/390/768/1440 Chromium, owner auth, add/history, revoked token + delayed private response, real scheduler, persisted restart, metrics and delete (synthetic probes only).")

if __name__=="__main__":main()
