from pathlib import Path
p = Path(__file__).resolve().parent / "dashboard" / "index.html"
s = p.read_text(encoding="utf-8")
anchor = '''  <p class="muted">Turn REAL task instructions from your own account into checked deliverables. Paste the instructions (and upload any input files); the right specialist does the work in an isolated folder, independent quality checks run, and you review, approve and submit yourself. AI tools only run when the platform/client rules allow it and you approve each run. Nothing here logs in, accepts work, submits or handles money.</p>
'''
card = anchor + '''  <div class="card" id="chromeBridgeCard" style="margin:12px 0">
   <div class="section-head"><div><h2>Google Chrome task execution bridge</h2><p class="muted">Connect the existing Google Chrome Default profile through the installed Playwright extension. The worker only uses a connected task tab and checks the platform capability registry before reading or changing anything.</p></div><div class="row" style="flex:0 0 auto"><button class="btn primary" id="chromeConnectBtn" onclick="connectChromeBridge()">Connect existing Chrome</button><button class="btn" onclick="loadChromeBridge()">Refresh</button></div></div>
   <div id="chromeBridgeState" class="banner warn">Chrome bridge is not connected.</div>
   <div id="chromeBridgeGate" class="muted" style="margin-top:8px">Checking platform execution permissions…</div>
  </div>
'''
assert anchor in s
s = s.replace(anchor, card, 1)

needle = '''async function loadExecutions(){
'''
insert = '''async function loadChromeBridge(){
 const r=await act(()=>api("GET","/api/chrome"));if(!r)return;
 const b=r.browser||{};
 E("chromeBridgeState").className="banner "+(b.running?"ok":"warn");
 E("chromeBridgeState").textContent=(b.running?"CONNECTED":"NOT CONNECTED")+" · "+(b.browser||"Google Chrome")+" · "+(b.profile||"Default")+" · "+(b.transport||"Playwright Chrome Extension");
 if(r.browser_execution_ready){
  E("chromeBridgeGate").textContent="Verified browser-execution platforms: "+(r.browser_execution_platforms||[]).join(", ")+".";
 }else{
  E("chromeBridgeGate").textContent="Platform gate: 0 of "+Number(r.platform_count||0)+" registered platforms currently authorize authenticated browser task execution. Chrome can be connected, but task tabs/actions remain locked until a platform's exact permission is verified and recorded.";
 }
}
async function connectChromeBridge(){
 const b=E("chromeConnectBtn");b.disabled=true;
 const r=await act(()=>api("POST","/api/chrome/connect",{}),"Playwright extension bridge started in Google Chrome.");
 b.disabled=false;
 if(r){await loadChromeBridge();toast("In Chrome, use the Playwright extension connection view to attach the existing task tab. Do not open a new platform account or share passwords here.")}
}

'''
assert needle in s
s = s.replace(needle, insert + needle, 1)

s = s.replace(
'''async function loadExecutions(){
 loadCentre();
''',
'''async function loadExecutions(){
 loadCentre();
 loadChromeBridge();
''', 1
)

p.write_text(s, encoding="utf-8")
print("Chrome status panel added to Execution Centre.")
