import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test, mock } from "node:test";
import { inspect } from "node:util";

const team = "synthetic-access.example.invalid";
const aud = "synthetic-ad-report";
const project = "demo-ad-report-privacy";
const email = "synthetic-private-admin@example.invalid";
const detail = "synthetic-private-provider-detail";
const token = "synthetic-private-access-token";
const account = "accounts/synthetic-private-publisher";
const preferred = "accounts/synthetic-private-preferred";
const key = generateKeyPairSync("rsa", { modulusLength: 2048 });
const encode = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
const unsigned = encode({ alg:"RS256", kid:"fixture" })+"."+encode({
  iss:"https://"+team, aud:[aud], email, exp:Math.floor(Date.now()/1000)+3600,
});
const jwt = unsigned+"."+sign("RSA-SHA256",Buffer.from(unsigned),key.privateKey).toString("base64url");
const env = { ADMIN_ACCESS_TEAM_DOMAIN:team, ADMIN_ACCESS_AUD:aud, FIREBASE_PROJECT_ID:project,
  FIREBASE_SERVICE_ACCOUNT_JSON:JSON.stringify({client_email:"fixture@example.invalid",
    private_key:key.privateKey.export({type:"pkcs8",format:"pem"}),token_uri:"https://oauth2.googleapis.com/token"}),
  ADMOB_CLIENT_ID:"synthetic-client",ADMOB_CLIENT_SECRET:"synthetic-secret",
  ADMOB_REFRESH_TOKEN:"synthetic-refresh",ADMOB_PUBLISHER_ID:preferred };
const base="https://firestore.googleapis.com/v1/projects/"+project+"/databases/(default)/documents";
const json=(data,status=200)=>new Response(JSON.stringify(data),{status});
const row={row:{dimensionValues:{APP:{value:"synthetic-app",displayLabel:"Synthetic App"},FORMAT:{value:"BANNER"},
  APP_VERSION_NAME:{value:"1.0.7"}},metricValues:{AD_REQUESTS:{integerValue:"12"},MATCHED_REQUESTS:{integerValue:"9"},
  IMPRESSIONS:{integerValue:"6"},ESTIMATED_EARNINGS:{microsValue:"2000000"}}}};
const cases=[
  ["deleted","today","AdMob token refresh failed: OAuth client was deleted."],
  ["token","today","AdMob token refresh failed. Check OAuth configuration and retry."],
  ["accounts","today","AdMob accounts fetch failed. Check account access and retry."],
  ["network","today","AdMob report fetch failed. Try again later."],
  ["transport","today","Ad performance report unavailable. Try again later."],
  ["version","today_latest","AdMob app-version report fetch failed. Try again later."],
  ["weekly","refresh","AdMob report fetch failed. Try again later."],
  ["baseline","refresh","Firestore data unavailable. Try again later."],
  ["legacy","report","AdMob token refresh failed: OAuth client was deleted."],
  ["auth","today",null],
  ["success","refresh",null],
];
for (const [scenario,type,issue] of cases){
  test("ad report diagnostics are bounded: "+scenario,async()=>{
    const {default:worker}=await import("../.test-dist/index.js?adReport="+scenario);
    const logs=[],writes=[];
    for(const level of ["warn","error","info","log"])mock.method(console,level,(...args)=>logs.push(inspect(args,{depth:8})));
    mock.method(globalThis,"fetch",async(url,init={})=>{
      const address=String(url);
      if(address==="https://"+team+"/cdn-cgi/access/certs"){
        if(scenario==="auth")throw new Error(detail+" "+jwt);
        return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"fixture"}]});
      }
      if(address==="https://oauth2.googleapis.com/token"){
        const form=new URLSearchParams(init.body);
        if(form.get("grant_type")==="refresh_token"){
          if(scenario==="deleted")return json({error:"deleted_client",error_description:"The OAuth client was deleted. "+detail+" "+token},401);
          if(scenario==="token")return json({error:"invalid_grant",error_description:detail+" "+token},400);
        }
        return json({access_token:token,expires_in:3600});
      }
      if(address==="https://admob.googleapis.com/v1/accounts"){
        if(scenario==="accounts")return json({error:{message:detail+" "+token}},403);
        return json({account:[{name:account}]});
      }
      if(address==="https://admob.googleapis.com/v1/"+account+"/networkReport:generate"){
        if(scenario==="transport")throw new Error(detail+" "+token);
        if(["network","version","weekly"].includes(scenario))return json({error:{message:detail+" "+token}},403);
        return json([row]);
      }
      if(address.startsWith("https://androidpublisher.googleapis.com/")){
        if(init.method==="POST")return json({id:"synthetic-edit"});
        if(init.method==="DELETE")return json({});
        return json({tracks:[{releases:[{versionCodes:["7"]}]}]});
      }
      if(address.startsWith(base+"/ad_performance_reports?")){
        return scenario==="baseline"?json({error:detail},403):json({documents:[]});
      }
      if(address===base+"/ad_performance_reports/latest"&&init.method==="GET"){
        return json({fields:{status:{stringValue:"error"},issue:{stringValue:"AdMob token refresh failed: The OAuth client was deleted. "+detail},
          today:{mapValue:{fields:{status:{stringValue:"error"},issue:{stringValue:detail+" "+token}}}}}});
      }
      if(address.startsWith(base+"/ad_performance_reports/")&&init.method==="PATCH"){
        writes.push(JSON.parse(init.body).fields);return json({});
      }
      throw new Error("Unexpected synthetic provider route");
    });
    try{
      const res=await worker.fetch(new Request("https://worker.example.invalid/adPerformance",{
        method:"POST",headers:{"content-type":"application/json","Cf-Access-Jwt-Assertion":jwt},
        body:JSON.stringify({type,catalog:[{packageName:"com.example.synthetic",appName:"Synthetic App"}]})
      }),env);
      const body=await res.json();
      if(scenario==="auth"){assert.equal(res.status,401);assert.deepEqual(body,{error:"Invalid Cloudflare Access token"});}
      else{
        assert.equal(res.status,200);
        if(scenario==="success"){
          assert.equal(body.status,"ok");assert.equal(body.totals.adRequests,12);assert.equal(body.totals.impressions,6);
          assert.equal(body.totals.earningsTry,2);assert.equal(body.issue,undefined);
        }else{
          assert.equal(body.status,"error");assert.equal(body.issue,issue);
          if(scenario==="legacy")assert.equal(body.today.issue,"Ad performance report unavailable. Try again later.");
          else assert.equal(body.totals.adRequests,0);
        }
      }
      for(const marker of [detail,token,jwt,email,account,preferred]){
        assert.ok(!logs.join("\n").includes(marker),"private marker in logs");
        assert.ok(!JSON.stringify(body).includes(marker),"private marker in response");
      }
      if(type==="refresh"){
        assert.equal(writes.length,2);
        for(const fields of writes){
          assert.equal(fields.actorEmail.stringValue,email,"audit attribution preserved");
          assert.equal(fields.status.stringValue,scenario==="success"?"ok":"error");
          if(issue)assert.equal(fields.issue.stringValue,issue);
          assert.ok(!JSON.stringify(fields.issue??{}).includes(detail));
          assert.ok(!JSON.stringify(fields.today??{}).includes(detail));
        }
      }else assert.equal(writes.length,0);
      if(scenario==="auth")assert.ok(logs.length>0);
    }finally{mock.restoreAll();}
  });
}
