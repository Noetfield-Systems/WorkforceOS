"""Durable employee schedules; dispatch through the existing customer ticket API."""
import asyncio
import logging
from datetime import datetime, timezone
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from .storage import database, uid

log = logging.getLogger(__name__)

class ScheduleInput(BaseModel):
    agent_id: str = Field(min_length=8,max_length=60)
    title: str = Field(min_length=3,max_length=140)
    instructions: str = Field(min_length=8,max_length=6000)
    first_run: datetime
    interval_minutes: int | None = Field(default=None,ge=60,le=10080)

class ToggleInput(BaseModel):
    enabled: bool

def initialize():
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS employee_schedules (
            id text PRIMARY KEY, workspace_id text NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            agent_id text NOT NULL REFERENCES agents(id), title text NOT NULL,
            instructions text NOT NULL, next_run timestamptz NOT NULL,
            interval_minutes integer CHECK(interval_minutes BETWEEN 60 AND 10080),
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS employee_schedule_runs (
            id text PRIMARY KEY, schedule_id text NOT NULL REFERENCES employee_schedules(id) ON DELETE CASCADE,
            due_at timestamptz NOT NULL, state text NOT NULL DEFAULT 'CLAIMED',
            ticket_id text, started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz, UNIQUE(schedule_id,due_at)
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS employee_schedule_due ON employee_schedules(next_run) WHERE enabled")

def install(app, authenticate, write):
    @app.get("/api/employee-schedules")
    def list_schedules(account=Depends(authenticate)):
        with database() as db:
            return {"schedules": db.execute("""SELECT s.*,r.state AS last_state,r.ticket_id AS last_ticket_id
                FROM employee_schedules s LEFT JOIN LATERAL
                (SELECT state,ticket_id FROM employee_schedule_runs WHERE schedule_id=s.id
                 ORDER BY due_at DESC LIMIT 1) r ON true
                WHERE s.workspace_id=%s ORDER BY s.created_at DESC LIMIT 30""",
                (account["workspace_id"],)).fetchall()}

    @app.post("/api/employee-schedules")
    def create_schedule(body:ScheduleInput,account=Depends(write)):
        if body.first_run.tzinfo is None or body.first_run <= datetime.now(timezone.utc):
            raise HTTPException(400,"FIRST_RUN_MUST_BE_FUTURE_WITH_TIMEZONE")
        tenant=account["workspace_id"]
        with database() as db:
            # Serialize per-workspace creation to enforce the schedule cap.
            db.execute("SELECT id FROM workspaces WHERE id=%s FOR UPDATE",(tenant,))
            if not db.execute("SELECT 1 FROM agents WHERE id=%s AND workspace_id=%s AND enabled",
                              (body.agent_id,tenant)).fetchone():
                raise HTTPException(404,"AGENT_NOT_FOUND")
            if db.execute("SELECT count(*) n FROM employee_schedules WHERE workspace_id=%s",(tenant,)).fetchone()["n"]>=30:
                raise HTTPException(409,"SCHEDULE_LIMIT_REACHED")
            sid=uid()
            db.execute("""INSERT INTO employee_schedules
                (id,workspace_id,agent_id,title,instructions,next_run,interval_minutes)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (sid,tenant,body.agent_id,body.title,body.instructions,body.first_run,body.interval_minutes))
        return {"id":sid,"state":"SCHEDULED"}

    @app.patch("/api/employee-schedules/{sid}")
    def toggle_schedule(sid:str,body:ToggleInput,account=Depends(write)):
        with database() as db:
            row=db.execute("""UPDATE employee_schedules SET enabled=%s
                WHERE id=%s AND workspace_id=%s AND (NOT %s OR next_run>now())
                RETURNING id,enabled""",(body.enabled,sid,account["workspace_id"],body.enabled)).fetchone()
            if not row:raise HTTPException(409,"SCHEDULE_NOT_FOUND_OR_PAST_DUE")
        return row

def claim():
    with database() as db:
        # Do not replay a possibly completed external dispatch after an interrupted process.
        # The underlying ticket remains visible in the inbox; no success is fabricated.
        db.execute("""UPDATE employee_schedule_runs SET state='INTERRUPTED',finished_at=now()
                      WHERE state='CLAIMED' AND started_at<now()-interval '15 minutes'""")
        row=db.execute("""SELECT s.* FROM employee_schedules s
            JOIN agents a ON a.id=s.agent_id AND a.workspace_id=s.workspace_id AND a.enabled
            WHERE s.enabled AND s.next_run<=now()
            AND NOT EXISTS(SELECT 1 FROM employee_schedule_runs r WHERE r.schedule_id=s.id AND r.state='CLAIMED')
            ORDER BY s.next_run FOR UPDATE OF s SKIP LOCKED LIMIT 1""").fetchone()
        if not row:return None
        rid=uid()
        db.execute("INSERT INTO employee_schedule_runs(id,schedule_id,due_at) VALUES (%s,%s,%s)",
                   (rid,row["id"],row["next_run"]))
        # Skip missed intervals rather than issuing a burst after downtime.
        db.execute("""UPDATE employee_schedules SET
            enabled=interval_minutes IS NOT NULL,
            next_run=CASE WHEN interval_minutes IS NULL THEN next_run
                ELSE now()+make_interval(mins=>interval_minutes) END WHERE id=%s""",(row["id"],))
        return {**row,"run_id":rid}

async def loop(dispatch):
    while True:
        try:
            row=claim()
            if row:
                state="DISPATCH_FAILED"
                ticket_id=None
                try:
                    response=await dispatch(row)
                    ticket_id=response.get("id")
                    state=response.get("state","UNKNOWN")
                except HTTPException as err:
                    state=str(err.detail)[:120]
                except Exception:
                    log.exception("Employee scheduled dispatch failed")
                with database() as db:
                    db.execute("""UPDATE employee_schedule_runs SET state=%s,ticket_id=%s,finished_at=now()
                        WHERE id=%s AND state='CLAIMED'""",(state,ticket_id,row["run_id"]))
        except Exception:
            log.exception("Employee scheduler iteration failed")
        await asyncio.sleep(30)
