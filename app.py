"""Webserver für die Gruppeneinteilung.  Start: uvicorn app:app --host 0.0.0.0 --port 8000"""
from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import solver as S

BASE = Path(__file__).parent
MAX_YAML_BYTES = 3_000_000
MAX_PARALLEL_JOBS = 2
JOB_TTL_S = 3600

app = FastAPI(title="Gruppeneinteilung (CP-SAT)")


class Req(BaseModel):
    yaml: str
    params: dict | None = None


class Job:
    def __init__(self):
        self.id = uuid.uuid4().hex[:12]
        self.status = "running"      # running | done | error
        self.created = time.time()
        self.progress: list[dict] = []
        self.outcome: dict | None = None
        self.yaml_text: str | None = None
        self.holder: dict = {}
        self.stop_requested = False
        self.params: S.Params | None = None


JOBS: dict[str, Job] = {}
LOCK = threading.Lock()


def _gc():
    now = time.time()
    for k in [k for k, j in JOBS.items() if j.status != "running" and now - j.created > JOB_TTL_S]:
        JOBS.pop(k, None)


def _parse(req: Req):
    if len(req.yaml.encode("utf-8", "ignore")) > MAX_YAML_BYTES:
        raise HTTPException(413, "Datei zu gross.")
    try:
        prm = S.Params.from_dict(req.params)
        people, kunst, issues, edges = S.parse_people(req.yaml, prm.schwerpunkte)
    except S.InputError as e:
        raise HTTPException(422, str(e))
    return prm, people, kunst, issues, edges


@app.get("/api/defaults")
def defaults():
    d = asdict(S.Params())
    d["worker"] = max(1, min(8, os.cpu_count() or 4))
    return d


@app.post("/api/inspect")
def inspect(req: Req):
    prm, people, kunst, issues, edges = _parse(req)
    demand = {f: {"prio1": 0, "prio2": 0, "prio3": 0} for f in prm.schwerpunkte}
    for p in people:
        for r, f in enumerate(p.prios):
            demand[f][f"prio{r + 1}"] += 1
    return {"personen": len(people), "kunst_optionen": kunst, "hinweise": issues,
            "gueltige_partnerwahlen": len(edges), "nachfrage": demand}


def _run(job: Job, prm, people, kunst, issues, edges):
    try:
        out = S.solve(people, kunst, edges, prm,
                      on_progress=lambda d: job.progress.append(d), solver_holder=job.holder)
        if "result" in out:
            job.yaml_text = S.to_yaml(out["result"], issues, prm)
        job.outcome = out
        job.status = "done"
    except Exception as e:  # noqa
        job.outcome = {"status": "error", "message": f"Interner Fehler: {e}"}
        job.status = "error"


@app.post("/api/solve")
def start(req: Req):
    prm, people, kunst, issues, edges = _parse(req)
    with LOCK:
        _gc()
        if sum(1 for j in JOBS.values() if j.status == "running") >= MAX_PARALLEL_JOBS:
            raise HTTPException(429, "Der Server rechnet bereits. Bitte später erneut versuchen.")
        job = Job()
        job.params = prm
        JOBS[job.id] = job
    threading.Thread(target=_run, args=(job, prm, people, kunst, issues, edges), daemon=True).start()
    return {"job": job.id, "hinweise": issues}


def _job(jid: str) -> Job:
    j = JOBS.get(jid)
    if not j:
        raise HTTPException(404, "Unbekannter Job.")
    return j


@app.get("/api/jobs/{jid}")
def poll(jid: str):
    j = _job(jid)
    return {"status": j.status, "elapsed": round(time.time() - j.created, 1),
            "zeitlimit": j.params.zeitlimit_s if j.params else None,
            "progress": j.progress[-200:], "outcome": j.outcome}


@app.post("/api/jobs/{jid}/stop")
def stop(jid: str):
    j = _job(jid)
    s = j.holder.get("solver")
    if s is not None and j.status == "running":
        s.StopSearch()
    return {"ok": True}


@app.get("/api/jobs/{jid}/result.yaml")
def download(jid: str):
    j = _job(jid)
    if not j.yaml_text:
        raise HTTPException(404, "Kein Ergebnis vorhanden.")
    return PlainTextResponse(j.yaml_text, media_type="application/x-yaml",
                             headers={"Content-Disposition": 'attachment; filename="gruppeneinteilung.yaml"'})


@app.get("/api/sample.yaml")
def sample():
    return FileResponse(BASE / "sample_data.yaml", media_type="application/x-yaml",
                        filename="beispiel_personen.yaml")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
