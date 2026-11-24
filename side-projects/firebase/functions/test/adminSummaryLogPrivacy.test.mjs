import assert from "node:assert/strict";
import { after,before,mock,test } from "node:test";
import { inspect } from "node:util";
import { createRequire } from "node:module";
const require=createRequire(import.meta.url);
const {initializeApp,getApps,getApp,deleteApp}=require("firebase-admin/app");
const {getAuth}=require("firebase-admin/auth");
const {getFirestore}=require("firebase-admin/firestore");
const logger=require("firebase-functions/logger");
const {adminGetFlavorHubSummary,adminGetAnalyticsSummary,adminGetRevenueSummary}=require("../lib/adminSummary.js");
const uid="synthetic-private-uid",email="synthetic@example.invalid",detail="synthetic-private-provider-message";
const pkg="com.synthetic.private";
let ownsApp=false,logs=[],scenario;
before(()=>{
  if(getApps().length===0){initializeApp({projectId:"demo-summary-safety"});ownsApp=true;}
  for(const level of ["warn","error","info"])mock.method(logger,level,(...args)=>logs.push(inspect(args,{depth:8})));
  mock.method(getAuth(),"verifyIdToken",async(_token,revoked)=>{assert.equal(revoked,true);return{uid,email};});
  mock.method(getFirestore(),"collection",name=>{
    if(name==="admins")return{doc:id=>{assert.equal(id,uid);return{get:async()=>({exists:true,data:()=>({enabled:true,role:"admin"})})}}};
    if(name==="coverage_reports"){
      return{orderBy:()=>({limit:()=>({get:async()=>{
        if(scenario==="flavor-error")throw new Error(detail);
        return{empty:true,docs:[]};
      }})})};
    }
    if(name==="purchase_verifications")return{where:()=>({get:async()=>{throw new Error(detail);}})};
    if(name==="ad_performance_reports")return{doc:()=>({get:async()=>({exists:false})})};
    assert.equal(name,"devices");
    const query={
      where(){return this;},
      count(){return{get:async()=>{throw new Error((scenario==="missing-index"?"FAILED_PRECONDITION ":"")+detail);}};},
      async get(){
        if(scenario==="analytics-error")throw new Error(detail);
        return{docs:[{data:()=>({packageName:pkg,updatedAt:Date.now(),notificationsEnabled:true})}]};
      }
    };return query;
  });
});
after(async()=>{mock.restoreAll();if(ownsApp)await deleteApp(getApp());});
async function invoke(handler){
  const headers={"content-type":"application/json",authorization:"Bearer synthetic-auth"};
  const req={method:"POST",headers,body:{packages:[pkg]},get(key){return headers[key.toLowerCase()];}};
  const res={status(code){this.code=code;return this;},json(body){this.payload=body;return this;},setHeader(){},getHeader(){},header(){return this;},end(){},on(){},writeHead(){}};
  await handler(req,res);return res;
}
for(const [name,handler,message] of [
  ["flavor-error",adminGetFlavorHubSummary,"Failed to load flavor hub summary"],
  ["analytics-error",adminGetAnalyticsSummary,"Failed to load analytics summary"],
  ["revenue-error",adminGetRevenueSummary,"Failed to load revenue summary"],
]){
  test("admin summary failure preserves safe diagnostics: "+name,async()=>{
    scenario=name;const start=logs.length;const res=await invoke(handler);
    assert.equal(res.code,500);assert.deepEqual(res.payload,{error:message});
    const output=logs.slice(start).join("\n");assert.ok(output.length>0);
    for(const marker of [uid,email,detail,pkg])assert.ok(!output.includes(marker),"private marker in logs");
  });
}
for(const [name,handler,kind] of [
  ["missing-index",adminGetFlavorHubSummary,"missing-index"],
  ["aggregate-error",adminGetAnalyticsSummary,"aggregate-failure"],
]){
  test("admin summary fallback preserves counts and bounded diagnostics: "+name,async()=>{
    scenario=name;const start=logs.length;const res=await invoke(handler);
    assert.equal(res.code,200);
    if(name==="missing-index")assert.deepEqual(res.payload.coverage,{[pkg]:{active:1,total:1}});
    else{assert.equal(res.payload.totalDevices,1);assert.equal(res.payload.activeDevices30d,1);assert.equal(res.payload.notificationsEnabled30d,1);}
    const output=logs.slice(start).join("\n");assert.ok(output.includes(kind));
    for(const marker of [uid,email,detail,pkg])assert.ok(!output.includes(marker),"private marker in logs");
  });
}
