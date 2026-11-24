import assert from "node:assert/strict";
import { before, after, mock, test } from "node:test";
import { inspect } from "node:util";
import { createRequire } from "node:module";
const require=createRequire(import.meta.url);
const {initializeApp,getApps,getApp,deleteApp}=require("firebase-admin/app");
const {getAuth}=require("firebase-admin/auth");
const {getFirestore}=require("firebase-admin/firestore");
const logger=require("firebase-functions/logger");
const {adPerformance}=require("../lib/adPerformanceReport.js");
const uid="synthetic-private-uid",email="synthetic-private-admin@example.invalid",detail="synthetic-private-provider-detail";
const token="synthetic-private-access-token",account="accounts/synthetic-private-publisher",preferred="accounts/synthetic-private-preferred";
const row={row:{dimensionValues:{APP:{value:"synthetic-app",displayLabel:"Synthetic App"},FORMAT:{value:"BANNER"}},
  metricValues:{AD_REQUESTS:{integerValue:"12"},MATCHED_REQUESTS:{integerValue:"9"},IMPRESSIONS:{integerValue:"6"},ESTIMATED_EARNINGS:{microsValue:"2000000"}}}};
const json=(data,status=200)=>new Response(JSON.stringify(data),{status});
let ownsApp=false,scenario,logs=[],writes=[];
const envKeys={ADMOB_CLIENT_ID:"synthetic-client",ADMOB_CLIENT_SECRET:"synthetic-secret",ADMOB_REFRESH_TOKEN:"synthetic-refresh",ADMOB_PUBLISHER_ID:preferred};
const savedEnv=Object.fromEntries(Object.keys(envKeys).map(k=>[k,process.env[k]]));
before(()=>{
  Object.assign(process.env,envKeys);
  if(getApps().length===0){initializeApp({projectId:"demo-ad-report-privacy"});ownsApp=true;}
  for(const level of ["warn","error","info"])mock.method(logger,level,(...args)=>logs.push(inspect(args,{depth:8})));
  mock.method(getAuth(),"verifyIdToken",async(_token,revoked)=>{assert.equal(revoked,true);return{uid,email};});
  mock.method(getFirestore(),"collection",name=>{
    if(name==="admins")return{doc:id=>{assert.equal(id,uid);return{get:async()=>({exists:true,data:()=>({enabled:true,role:"admin"})})}}};
    assert.equal(name,"ad_performance_reports");
    return {listDocuments:async()=>{if(scenario==="index")throw new Error("The query requires an index. "+detail);return [];},
      doc:id=>({get:async()=>{
        if(scenario==="read-error")throw new Error(detail);
        return {exists:true,data:()=>({status:"error",issue:"AdMob token refresh failed: The OAuth client was deleted. "+detail,
          today:{status:"error",issue:detail+" "+token},actorUid:uid,actorEmail:email})};
      },set:async(data,options)=>{writes.push({id,data,options});}})};
  });
  mock.method(globalThis,"fetch",async(url)=>{
    const address=String(url);
    if(address==="https://oauth2.googleapis.com/token"){
      if(scenario==="deleted")return json({error:"deleted_client",error_description:"The OAuth client was deleted. "+detail},401);
      if(scenario==="token")return json({error:"invalid_grant",error_description:detail+" "+token},400);
      return json({access_token:token});
    }
    if(address==="https://admob.googleapis.com/v1/accounts"){
      if(scenario==="accounts")return json({error:{message:detail+" "+token}},403);
      return json({account:[{name:account}]});
    }
    if(address==="https://admob.googleapis.com/v1/"+account+"/networkReport:generate"){
      if(scenario==="transport")throw new Error(detail+" "+token);
      if(["network","weekly"].includes(scenario))return json({error:{message:detail+" "+token}},403);
      return json([row]);
    }
    throw new Error("Unexpected synthetic provider route");
  });
});
after(async()=>{mock.restoreAll();if(ownsApp)await deleteApp(getApp());for(const [k,v] of Object.entries(savedEnv)){if(v===undefined)delete process.env[k];else process.env[k]=v;}});
async function invoke(type){
  const headers={"content-type":"application/json",authorization:"Bearer synthetic-auth"};
  const req={method:"POST",headers,body:{type},get(key){return headers[key.toLowerCase()];}};
  const res={status(code){this.code=code;return this;},json(body){this.payload=body;return this;},setHeader(){},getHeader(){},header(){return this;},end(){},on(){},writeHead(){}};
  await adPerformance(req,res);return res;
}
for(const [name,type,issue] of [
  ["deleted","today","AdMob token refresh failed: OAuth client was deleted."],
  ["token","today","AdMob token refresh failed. Check OAuth configuration and retry."],
  ["accounts","today","AdMob accounts fetch failed. Check account access and retry."],
  ["network","today","AdMob report fetch failed. Try again later."],
  ["transport","today","Ad performance report unavailable. Try again later."],
  ["weekly","refresh","AdMob report fetch failed. Try again later."],
  ["index","refresh","Firestore query requires an index. Check index configuration."],
  ["legacy","report","AdMob token refresh failed: OAuth client was deleted."],
  ["read-error","synthetic-private-request-type",null],
  ["success","refresh",null],
]){
  test("ad report diagnostics are bounded: "+name,async()=>{
    scenario=name;logs=[];writes=[];
    const res=await invoke(type);
    if(name==="read-error"){assert.equal(res.code,500);assert.deepEqual(res.payload,{error:"Failed to load ad performance data"});}
    else{
      assert.equal(res.code,200);
      if(name==="success"){assert.equal(res.payload.status,"ok");assert.equal(res.payload.totals.adRequests,12);assert.equal(res.payload.totals.earningsTry,2);assert.equal(res.payload.issue,undefined);}
      else{assert.equal(res.payload.status,"error");assert.equal(res.payload.issue,issue);}
      if(name==="legacy"){assert.equal(res.payload.today.issue,"Ad performance report unavailable. Try again later.");assert.equal(res.payload.actorUid,uid);}
    }
    for(const marker of [detail,token,uid,email,account,preferred,"synthetic-private-request-type"])assert.ok(!logs.join("\n").includes(marker),"private marker in logs");
    assert.ok(!JSON.stringify(res.payload).includes(detail));
    assert.ok(!JSON.stringify(res.payload).includes(token));
    if(type==="refresh"){
      assert.equal(writes.length,2);
      for(const {data,options} of writes){assert.equal(data.actorUid,uid);assert.equal(data.actorEmail,email);assert.equal(options.merge,true);assert.equal(data.status,name==="success"?"ok":"error");if(issue)assert.equal(data.issue,issue);assert.ok(!JSON.stringify(data.issue??{}).includes(detail));}
    }else assert.equal(writes.length,0);
  });
}
