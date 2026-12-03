"""Employee desk black-box tests using a disposable PostgreSQL database."""
import asyncio
import os
import unittest
import uuid
from datetime import datetime,timedelta,timezone
from fastapi.testclient import TestClient
os.environ["ENVIRONMENT"]="development"
os.environ.pop("WORKFORCE_FABRIC_GATEWAY_KEY",None)
from app.main import app,_scheduled_employee_ticket
from app.storage import database
from app import employee_schedules

def headers(csrf=None):
    h={"X-Workforce-Request":"workspace","Content-Type":"application/json"}
    if csrf:h["X-CSRF-Token"]=csrf
    return h

class EmployeeDeskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=TestClient(app)
        cls.root.__enter__()
    @classmethod
    def tearDownClass(cls):cls.root.__exit__(None,None,None)

    def signup(self):
        c=TestClient(app)
        r=c.post("/api/register",headers=headers(),json={"email":"desk_"+uuid.uuid4().hex+"@example.org",
            "password":"Strong QA password 123","workspace_name":"Test business","goal":"Improve our weekly operations"})
        self.assertEqual(r.status_code,200,r.text)
        return c,headers(r.json()["csrf"]),r.json()["account"]["workspace_id"]

    def hire(self,c,h):
        t=c.post("/api/teams",headers=h,json={"template":"blank","name":"Business team","mission":"Support business operations"})
        self.assertEqual(t.status_code,200,t.text)
        a=c.post("/api/agents",headers=h,json={"team_id":t.json()["id"],"name":"Ari","role":"Business development",
            "instructions":"Prepare useful and truthful business recommendations.","monthly_budget":2})
        self.assertEqual(a.status_code,200,a.text)
        return a.json()["id"]

    def test_page_and_assets(self):
        for path in ("/employee-desk","/employee-desk/","/static/employee-desk.css","/static/employee-desk.js"):
            r=self.root.get(path)
            self.assertEqual(r.status_code,200,path)
        self.assertIn('id="content"',self.root.get("/employee-desk").text)
        for path in ("/api/employee-schedules","/api/employee-workspaces"):
            self.assertEqual(self.root.get(path).status_code,401)

    def test_workspaces_isolate_brain_employees_and_chat(self):
        a,h,original=self.signup();b,hb,foreign=self.signup()
        agent=self.hire(a,h)
        knowledge=a.post("/api/knowledge",headers=h,json={"title":"Brand tone","content":"Use clear concrete language and avoid unsupported claims."})
        self.assertEqual(knowledge.status_code,200,knowledge.text)
        body={"agent_id":agent,"message":"Create a useful weekly business plan","request_id":uuid.uuid4().hex}
        missing=a.post("/api/employee-chat",headers=headers(),json=body)
        self.assertEqual(missing.status_code,403)
        chat=a.post("/api/employee-chat",headers=h,json=body)
        self.assertEqual(chat.status_code,200,chat.text)
        self.assertEqual(chat.json()["state"],"RUNTIME_NOT_CONNECTED")
        ticket=chat.json()["id"]
        self.assertEqual(a.get("/api/tickets/"+ticket).json()["knowledge"][0]["id"],knowledge.json()["id"])
        same=a.post("/api/employee-chat",headers=h,json=body)
        self.assertEqual(same.json()["id"],ticket)
        self.assertEqual(a.post("/api/employee-chat",headers=h,json={**body,"message":"Different request entirely"}).status_code,409)
        self.assertEqual(b.post("/api/employee-chat",headers=hb,json=body).status_code,404)
        new=a.post("/api/employee-workspaces",headers=h,json={"name":"Second business"})
        self.assertEqual(new.status_code,200,new.text)
        second=new.json()["id"]
        self.assertEqual(a.get("/api/session").json()["account"]["workspace_id"],second)
        self.assertEqual(a.get("/api/state").json()["agents"],[])
        self.assertEqual(a.get("/api/state").json()["knowledge"],[])
        self.assertEqual(a.get("/api/tickets/"+ticket).status_code,404)
        self.assertEqual(b.post("/api/employee-workspaces/"+second+"/select",headers=hb,json={}).status_code,404)
        self.assertEqual(a.post("/api/employee-workspaces/"+original+"/select",headers=h,json={}).status_code,200)
        self.assertEqual(a.get("/api/session").json()["account"]["workspace_id"],original)
        self.assertEqual(len(a.get("/api/state").json()["tickets"]),1)

    def test_schedule_dispatch_and_isolation(self):
        a,h,tenant=self.signup();b,hb,_=self.signup()
        agent=self.hire(a,h)
        body={"agent_id":agent,"title":"Weekly review","instructions":"Prepare the weekly review from available facts.",
              "first_run":(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),"interval_minutes":1440}
        self.assertEqual(b.post("/api/employee-schedules",headers=hb,json=body).status_code,404)
        self.assertEqual(a.post("/api/employee-schedules",headers=headers(),json=body).status_code,403)
        s=a.post("/api/employee-schedules",headers=h,json=body)
        self.assertEqual(s.status_code,200,s.text)
        sid=s.json()["id"]
        self.assertEqual(b.get("/api/employee-schedules").json()["schedules"],[])
        self.assertEqual(b.patch("/api/employee-schedules/"+sid,headers=hb,json={"enabled":False}).status_code,409)
        self.assertEqual(a.patch("/api/employee-schedules/"+sid,headers=h,json={"enabled":False}).status_code,200)
        self.assertEqual(a.patch("/api/employee-schedules/"+sid,headers=h,json={"enabled":True}).status_code,200)
        with database() as db:
            db.execute("UPDATE employee_schedules SET next_run=now()-interval '1 minute' WHERE id=%s",(sid,))
        claimed=employee_schedules.claim()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["id"],sid)
        self.assertIsNone(employee_schedules.claim())
        output=asyncio.run(_scheduled_employee_ticket(claimed))
        self.assertEqual(output["state"],"RUNTIME_NOT_CONNECTED")
        self.assertFalse(output["executed"])
        self.assertEqual(len(a.get("/api/state").json()["tickets"]),1)
        self.assertEqual(len(b.get("/api/state").json()["tickets"]),0)

if __name__=="__main__":unittest.main()
