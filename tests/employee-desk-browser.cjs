/* Employee Desk: real local app and DB, no production customer records. */
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {chromium}=require("playwright");
const origin="http://127.0.0.1:8088";
const output=path.join(process.cwd(),"artifacts","premium-marketplace");
fs.mkdirSync(output,{recursive:true});
(async()=>{
 const browser=await chromium.launch({headless:true,args:["--no-sandbox"]});
 try{
  for(const [name,viewport] of [["desktop",{width:1440,height:900}],["mobile",{width:390,height:844}]]){
   const page=await browser.newPage({viewport});
   const errors=[];page.on("pageerror",e=>errors.push(e.message));
   const nav=async view=>{
    if(name==="mobile")await page.locator("#menu").click();
    await page.locator('#nav [data-view="'+view+'"]').click();
   };
   const screenshot=async suffix=>{
    const g=await page.evaluate(()=>({w:document.documentElement.clientWidth,s:document.documentElement.scrollWidth}));
    assert(g.s<=g.w+5,name+" "+suffix+" overflow "+JSON.stringify(g));
    await page.screenshot({path:path.join(output,"desk-"+name+"-"+suffix+".png"),fullPage:true,animations:"disabled"});
   };
   assert.equal((await page.goto(origin+"/employee-desk")).status(),200);
   await page.waitForFunction(()=>document.querySelector("#runtime").textContent==="Sign in to start");
   assert.equal(await page.locator(".employee").count(),12);
   await screenshot("home");
   const email="employee-browser-"+name+"-"+Date.now()+"@example.org";
   await page.getByRole("button",{name:"Create your workspace"}).click();
   await page.locator("#authform [name=email]").fill(email);
   await page.locator("#authform [name=password]").fill("Correct Horse 2026");
   await page.locator("#authform [name=workspace_name]").fill("Browser QA "+name);
   await page.locator("#authform [type=submit]").click();
   await page.waitForFunction(()=>document.querySelector("#account").textContent.includes("@example.org"));
   await nav("brain");
   await page.getByLabel("Title",{exact:true}).fill("Company facts");
   await page.getByLabel("Business knowledge",{exact:true}).fill("We sell business workflow software to independent professional teams.");
   await page.getByRole("button",{name:"Save knowledge"}).click();
   await page.getByRole("button",{name:/Company facts/}).waitFor();
   await screenshot("brain");
   await nav("employees");
   await page.locator(".employee").first().getByRole("button",{name:"Hire employee"}).click();
   await page.getByRole("heading",{name:"Chat with Ari"}).waitFor();
   await page.getByRole("button",{name:"Find new opportunities"}).click();
   await page.getByLabel("Message",{exact:true}).fill("Prepare a weekly strategy for our customer segment.");
   await page.getByRole("button",{name:"Send message"}).click();
   await page.getByRole("button",{name:/Prepare a weekly strategy/}).waitFor();
   await screenshot("chat");
   await page.getByRole("button",{name:/Prepare a weekly strategy/}).click();
   await page.locator("#detail").waitFor({state:"visible"});
   assert((await page.locator("#result").innerText()).includes("No source output is available yet."));
   await page.locator("#close-detail").click();
   await nav("automations");
   await page.getByLabel("Title",{exact:true}).fill("Weekly review");
   await page.getByLabel("Instructions",{exact:true}).fill("Prepare the weekly review from available facts.");
   const tomorrow=await page.evaluate(()=>{const d=new Date(Date.now()+86400000);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16)});
   await page.getByLabel("First run (local time)").fill(tomorrow);
   await page.getByLabel("Repeat",{exact:true}).selectOption("10080");
   await page.getByRole("button",{name:"Schedule work"}).click();
   await page.getByRole("heading",{name:"Weekly review"}).waitFor();
   await page.getByRole("button",{name:"Pause",exact:true}).click();
   await page.getByRole("button",{name:"Resume",exact:true}).waitFor();
   await screenshot("automations");
   await nav("settings");
   await page.locator("#content").getByLabel("Business name",{exact:true}).fill("Separate project");
   await page.getByRole("button",{name:"Create workspace",exact:true}).click();
   await page.waitForFunction(()=>document.querySelector("#workspace select").selectedOptions[0].textContent==="Separate project");
   await nav("brain");
   assert(await page.getByText("No saved knowledge yet.").isVisible());
   if(name==="mobile")await page.locator("#menu").click();
   await Promise.all([page.waitForResponse(r=>r.url().endsWith("/api/employee-workspaces")&&r.request().method()==="GET"&&r.ok()),page.locator("#workspace select").selectOption({label:"Browser QA "+name})]);
   await page.waitForFunction(()=>document.querySelector("#workspace select").selectedOptions[0].textContent.startsWith("Browser QA"));
   if(name==="mobile"&&await page.locator("body").evaluate(b=>b.classList.contains("menu-open")))await page.locator("#menu").click();
   await nav("brain");
   await page.getByRole("button",{name:/Company facts/}).waitFor();
   assert.deepEqual(errors,[],name+" page errors");
   console.log("PASS Employee Desk",name,"registration, knowledge, employee, chat, schedules, workspace isolation");
   await page.close();
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
