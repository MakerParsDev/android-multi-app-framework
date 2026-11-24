import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test, mock } from "node:test";
import { inspect } from "node:util";

const team = "synthetic-access.example.invalid";
const aud = "synthetic-summary-aud";
const project = "demo-summary-safety";
const email = "synthetic-admin@example.invalid";
const detail = "synthetic-private-provider-detail";
const token = "synthetic-private-oauth-token";
const pkg = "com.synthetic.private";
const key = generateKeyPairSync("rsa", { modulusLength: 2048 });
const encode = (data) => Buffer.from(JSON.stringify(data)).toString("base64url");
const unsigned = encode({ alg: "RS256", kid: "test-key" }) + "." +
  encode({ iss: "https://" + team, aud: [aud], email, exp: Math.floor(Date.now()/1000) + 3600 });
const jwt = unsigned + "." + sign("RSA-SHA256", Buffer.from(unsigned), key.privateKey).toString("base64url");
const env = { ADMIN_ACCESS_TEAM_DOMAIN: team, ADMIN_ACCESS_AUD: aud, FIREBASE_PROJECT_ID: project,
  FIREBASE_SERVICE_ACCOUNT_JSON: JSON.stringify({ client_email: "fixture@example.invalid",
    private_key: key.privateKey.export({ type: "pkcs8", format: "pem" }), token_uri: "https://oauth2.googleapis.com/token" }) };
const base = "https://firestore.googleapis.com/v1/projects/" + project + "/databases/(default)/documents";
const json = (data,status=200) => new Response(JSON.stringify(data), { status });
const routes = [
  ["adminGetFlavorHubSummary", "coverage_reports"],
  ["adminGetAnalyticsSummary", "devices"],
  ["adminGetRevenueSummary", "purchase_verifications"],
  ["adminListScheduledEvents", "scheduled_events"],
];
function request(route) {
  return new Request("https://worker.example.invalid/"+route, { method:"POST",
    headers:{"content-type":"application/json","Cf-Access-Jwt-Assertion":jwt},
    body:JSON.stringify({packages:[pkg]}) });
}
for (const [route,collection] of routes) {
  for (const scenario of ["auth-error","list-error","credential-error"]) {
    test("admin reads fail safely without false empty data: "+route+" "+scenario, async () => {
      const { default: worker } = await import("../.test-dist/index.js?summary="+route+scenario);
      const logs=[],calls=[];
      for(const level of ["warn","error","info","log"]) mock.method(console,level,(...args)=>logs.push(inspect(args,{depth:8})));
      mock.method(globalThis,"fetch",async (url)=>{
        const address=String(url);calls.push(address);
        if(address==="https://"+team+"/cdn-cgi/access/certs") {
          if(scenario==="auth-error") throw new Error(detail+" "+jwt);
          return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
        }
        if(address==="https://oauth2.googleapis.com/token") {
          return scenario==="credential-error"?json({error:detail},403):json({access_token:token,expires_in:3600});
        }
        if(address.startsWith(base+"/"+collection+"?")) return json({error:detail+" "+token},403);
        // Allow old code to finish and expose a false-success response.
        if(address===base+":runAggregationQuery") return json([{result:{aggregateFields:{deviceCount:{integerValue:"0"}}}}]);
        if(address.startsWith(base+"/coverage_reports?")) return json({documents:[]});
        if(address===base+"/ad_performance_reports/latest") return json({},404);
        throw new Error("Unexpected synthetic provider route");
      });
      try{
        const response=await worker.fetch(request(route),env);
        const body=await response.json();
        assert.equal(response.status,scenario==="auth-error"?401:502);
        assert.deepEqual(body,{error:scenario==="auth-error"?"Invalid Cloudflare Access token":"Firestore data unavailable. Try again later."});
        assert.ok(logs.length>0);
        for(const marker of [detail,token,jwt,email,pkg]){
          assert.ok(!logs.join("\n").includes(marker),"private marker in logs");
          assert.ok(!JSON.stringify(body).includes(marker));
        }
        if(scenario==="auth-error") assert.equal(calls.length,1);
        if(scenario==="credential-error") assert.equal(calls.filter(u=>u.startsWith(base)).length,0);
      }finally{mock.restoreAll();}
    });
  }
}
test("admin summary discards partial pages and retries only on a new request",async()=>{
  const { default: worker }=await import("../.test-dist/index.js?summary=partial");
  const logs=[];let calls=0;let fail=true;
  mock.method(console,"error",(...args)=>logs.push(inspect(args,{depth:8})));
  mock.method(globalThis,"fetch",async(url)=>{
    const address=String(url);
    if(address==="https://"+team+"/cdn-cgi/access/certs")return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
    if(address==="https://oauth2.googleapis.com/token")return json({access_token:token,expires_in:3600});
    if(address.startsWith(base+"/coverage_reports?")){
      calls++;
      if(new URL(address).searchParams.has("pageToken"))return fail?json({error:detail},403):json({documents:[]});
      return json({documents:[{name:base+"/coverage_reports/synthetic",fields:{
        days:{integerValue:"30"},generatedAt:{stringValue:"2026-11-24T00:00:00Z"},
        byPackage:{arrayValue:{values:[{mapValue:{fields:{packageName:{stringValue:pkg},activeDeviceCount:{integerValue:"2"},totalDeviceCount:{integerValue:"4"}}}}]}}
      }}],nextPageToken:"next"});
    }
    throw new Error("Unexpected synthetic provider route");
  });
  try{
    const first=await worker.fetch(request("adminGetFlavorHubSummary"),env);
    assert.equal(first.status,502);
    assert.deepEqual(await first.json(),{error:"Firestore data unavailable. Try again later."});
    assert.equal(calls,2);
    assert.ok(!logs.join("\n").includes(detail));
    fail=false;
    const second=await worker.fetch(request("adminGetFlavorHubSummary"),env);
    assert.equal(second.status,200);
    const result=await second.json();
    assert.deepEqual(result.coverage,{[pkg]:{active:2,total:4}});
    assert.equal(calls,4);
    const third=await worker.fetch(request("adminGetFlavorHubSummary"),env);
    assert.deepEqual(await third.json(),result);
    assert.equal(calls,4,"only successful full data cached");
  }finally{mock.restoreAll();}
});
test("admin summary transport exception stays private",async()=>{
  const {default:worker}=await import("../.test-dist/index.js?summary=transport");
  const logs=[];
  mock.method(console,"error",(...args)=>logs.push(inspect(args,{depth:8})));
  mock.method(globalThis,"fetch",async(url)=>{
    const address=String(url);
    if(address==="https://"+team+"/cdn-cgi/access/certs")return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
    if(address==="https://oauth2.googleapis.com/token")return json({access_token:token,expires_in:3600});
    throw new Error(detail+" "+token);
  });
  try{
    const response=await worker.fetch(request("adminGetAnalyticsSummary"),env);
    assert.equal(response.status,500);
    assert.deepEqual(await response.json(),{error:"Internal server error"});
    assert.ok(logs.length>0);
    assert.ok(!logs.join("\n").includes(detail));
    assert.ok(!logs.join("\n").includes(token));
  }finally{mock.restoreAll();}
});
