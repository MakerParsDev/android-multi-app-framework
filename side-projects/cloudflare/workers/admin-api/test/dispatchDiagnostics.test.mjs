import assert from "node:assert/strict";
import { generateKeyPairSync } from "node:crypto";
import { test, mock } from "node:test";
import { inspect } from "node:util";
const key=generateKeyPairSync("rsa",{modulusLength:2048});
const project="demo-dispatch-safety", tz="Europe/Istanbul";
const id="synthetic-private-event-id", name="synthetic-private-event-name", topic="synthetic-private-topic";
const detail="synthetic-private-provider-error", access="synthetic-private-oauth-token";
const token="synthetic-private-fcm-token".padEnd(100,"x"), goodToken="synthetic-private-valid-token".padEnd(100,"y");
const pkg="com.synthetic.private", deviceId="synthetic-private-device-id";
const title="synthetic-private-title", body="synthetic-private-body";
const now=new Date("2026-11-24T09:00:00Z");
const base="https://firestore.googleapis.com/v1/projects/"+project+"/databases/(default)/documents";
const env={FIREBASE_PROJECT_ID:project,FIREBASE_SERVICE_ACCOUNT_JSON:JSON.stringify({
    client_email:"fixture@example.invalid",private_key:key.privateKey.export({type:"pkcs8",format:"pem"}),token_uri:"https://oauth2.googleapis.com/token"
})};
const json=(data,status=200)=>Response.json(data,{status});
function encode(v){
    if(Array.isArray(v))return {arrayValue:{values:v.map(encode)}};
    if(typeof v==="boolean")return {booleanValue:v};
    if(typeof v==="string")return {stringValue:v};
    return {mapValue:{fields:fields(v)}};
}
function fields(v){return Object.fromEntries(Object.entries(v).map(([k,x])=>[k,encode(x)]));}
function doc(collection,docId,value){return {document:{name:base+"/"+collection+"/"+docId,fields:fields(value)}};}
function event(recurring=false){
    const value={type:"daily",name,topic,localDeliveryTime:"12:00",targetTimezones:[tz],packages:[pkg],
        title:{tr:title},body:{tr:body},status:"scheduled",sentTimezones:recurring?[tz]:[]};
    const result=doc("scheduled_events",id,value);
    if(recurring){result.document.fields.recurrence=encode("daily");result.document.fields.lastResetAt={timestampValue:"2026-11-23T09:00:00Z"};}
    return result;
}
for(const scenario of ["success","no-devices","recurrence","event-error","list-transport","list-http","list-credentials","device-query-http","device-query-recovery","cleanup-http","delete-http","cleanup-transport","cleanup-quota","delete-transport"]){
    test("scheduled dispatch diagnostics are bounded: "+scenario,async()=>{
        const {default:worker}=await import("../.test-dist/index.js?dispatch="+scenario);
        mock.timers.enable({apis:["Date"],now});
        const logs=[],writes=[],sends=[],deletes=[],queries=[];
        let recovered=false;
        const cleanupFailure=["cleanup-transport","cleanup-quota","delete-transport"].includes(scenario);
        for(const level of ["info","warn","error","log"])mock.method(console,level,(...args)=>logs.push(args));
        mock.method(globalThis,"fetch",async(url,init={})=>{
            const address=String(url);
            if(address==="https://oauth2.googleapis.com/token")return scenario==="list-credentials"?json({error:detail},403):json({access_token:access,expires_in:3600});
            if(address===base+":runQuery"){
                const query=JSON.parse(init.body).structuredQuery;queries.push(query);
                if(query.from[0].collectionId==="scheduled_events"){
                    if(scenario==="list-transport")throw new Error(detail+" "+access);
                    if(scenario==="list-http")return json({error:detail+" "+access},403);
                    if(cleanupFailure&&writes.some(w=>w.status?.stringValue==="sent"))return json([]);
                    return json([event(scenario==="recurrence")]);
                }
                assert.equal(query.from[0].collectionId,"devices");
                if(query.where.fieldFilter){
                    assert.equal(query.where.fieldFilter.value.stringValue,token);
                    if(scenario==="cleanup-http")return json({error:detail+" "+token},403);
                    if(scenario==="cleanup-transport")throw new Error(detail+" "+token);
                    if(scenario==="cleanup-quota")return json({error:detail+" "+token},429);
                    return json([doc("devices",deviceId,{fcmToken:token})]);
                }
                if(scenario==="event-error")throw new Error(detail+" "+token);
                if(scenario==="device-query-http"||(scenario==="device-query-recovery"&&!recovered))return json({error:detail+" "+token},403);
                if(scenario==="no-devices")return json([]);
                const rows=[{fcmToken:goodToken,locale:"tr-TR",packageName:pkg},{fcmToken:token,locale:"tr-TR",packageName:pkg},
                    {fcmToken:"excluded".padEnd(100,"z"),locale:"tr-TR",packageName:"com.other"}];
                return json(rows.map((row,i)=>doc("devices","fixture-"+i,row)));
            }
            if(address==="https://fcm.googleapis.com/v1/projects/"+project+"/messages:send"){
                const message=JSON.parse(init.body).message;sends.push(message);
                return message.token===token?json({error:{message:"UNREGISTERED "+detail}},404):json({name:"fixture-message"});
            }
            if(address.startsWith(base+"/scheduled_events/")&&init.method==="PATCH"){
                writes.push(JSON.parse(init.body).fields);return json({});
            }
            if(address===base+"/devices/"+deviceId&&init.method==="DELETE"){
                deletes.push(deviceId);
                if(scenario==="delete-transport")throw new Error(detail+" "+deviceId);
                return scenario==="delete-http"?json({error:detail+" "+token},403):json({});
            }
            throw new Error("Unexpected synthetic provider route");
        });
        try{
            await worker.scheduled({cron:"0 * * * *"},env);
            if(scenario==="device-query-recovery"){
                assert.deepEqual(sends,[]);assert.deepEqual(writes,[]);assert.deepEqual(deletes,[]);
                recovered=true;
                await worker.scheduled({cron:"0 * * * *"},env);
            }
            const delivery=["success","recurrence","cleanup-http","delete-http","device-query-recovery","cleanup-transport","cleanup-quota","delete-transport"].includes(scenario);
            assert.deepEqual(sends.map(m=>m.token),delivery?[goodToken,token]:[]);
            for(const m of sends){
                assert.deepEqual(m.notification,{title,body});assert.equal(m.data.eventId,id);assert.equal(m.data.type,"daily");
            }
            assert.deepEqual(deletes,delivery&&!["cleanup-http","cleanup-transport","cleanup-quota"].includes(scenario)?[deviceId]:[]);
            if(scenario==="recurrence"){
                assert.equal(writes.length,2);
                assert.deepEqual(writes[0].sentTimezones,encode([]));
                assert.equal(writes[0].lastResetAt.timestampValue,now.toISOString());
                assert.deepEqual(writes[1],fields({sentTimezones:[tz]}));
            }else if(delivery||scenario==="no-devices"){
                assert.deepEqual(writes,[fields({sentTimezones:[tz],status:"sent"})]);
            }else assert.deepEqual(writes,[]);
            if(cleanupFailure){
                const queryCount=queries.length;
                await worker.scheduled({cron:"0 * * * *"},env);
                if(scenario==="cleanup-quota"){
                    assert.equal(queries.length,queryCount,"read quota cooldown must remain active");
                    mock.timers.setTime(now.getTime()+6*60_000);
                    await worker.scheduled({cron:"0 * * * *"},env);
                }
                assert.equal(queries.length,queryCount+1,"only the next scheduled-event lookup");
                assert.equal(sends.length,2,"confirmed delivery state prevents replay");
                assert.equal(writes.length,1);
            }
            const output=inspect(logs,{depth:8});
            if(cleanupFailure)assert.ok(output.includes("invalid token cleanup failed"),"cleanup failure must remain observable");
            for(const marker of [id,name,topic,detail,access,token,goodToken,deviceId,pkg,title,body,tz]){
                assert.ok(!output.includes(marker),"private marker in dispatch logs");
            }
            if(["list-transport","list-http","list-credentials"].includes(scenario)){
                assert.ok(output.includes("scheduled notification dispatch failed"));
                assert.ok(!output.includes("no scheduled events"));
            }
            if(["event-error","device-query-http","device-query-recovery"].includes(scenario))assert.ok(output.includes("dispatchNotifications event failed"));
            if(["list-http","device-query-http","cleanup-http"].includes(scenario))assert.ok(output.includes("runQuery failed")&&output.includes("403"));
            if(scenario==="delete-http")assert.ok(output.includes("firestore delete failed")&&output.includes("403"));
        }finally{mock.restoreAll();mock.timers.reset();}
    });
}

for (const scenario of ["reset-http", "reset-credentials", "reset-recovery", "reset-continue", "mark-http", "mark-empty-http", "mark-empty-credentials"]) {
    test("scheduled dispatch requires confirmed state writes: " + scenario, async () => {
        const {default:worker}=await import("../.test-dist/index.js?state-write="+scenario);
        mock.timers.enable({apis:["Date"],now});
        const logs=[],writes=[],sends=[],queries=[];
        let credentialsBlocked=false;
        let exchanges=0;
        let recovered=false;
        const reset=scenario.startsWith("reset-");
        const empty=scenario.startsWith("mark-empty");
        const credentialFailure=scenario.endsWith("-credentials");
        const secondId="synthetic-second-event";
        for(const level of ["info","warn","error","log"])mock.method(console,level,(...args)=>logs.push(args));
        mock.method(globalThis,"fetch",async(url,init={})=>{
            const address=String(url);
            if(address==="https://oauth2.googleapis.com/token"){
                exchanges++;
                return credentialsBlocked?json({error:detail},403):json({access_token:access,expires_in:credentialFailure?60:3600});
            }
            if(address===base+":runQuery"){
                const query=JSON.parse(init.body).structuredQuery;queries.push(query.from[0].collectionId);
                if(query.from[0].collectionId==="scheduled_events"){
                    if(scenario==="reset-credentials")credentialsBlocked=true;
                    const result=[event(reset)];
                    if(scenario==="reset-continue"){
                        const second=event(false);second.document.name=base+"/scheduled_events/"+secondId;result.push(second);
                    }
                    return json(result);
                }
                if(scenario==="mark-empty-credentials")credentialsBlocked=true;
                assert.equal(query.from[0].collectionId,"devices");
                return json(empty?[]:[doc("devices",deviceId,{fcmToken:goodToken,locale:"tr-TR",packageName:pkg})]);
            }
            if(address==="https://fcm.googleapis.com/v1/projects/"+project+"/messages:send"){
                sends.push(JSON.parse(init.body).message);return json({name:"fixture-message"});
            }
            if(address.startsWith(base+"/scheduled_events/")&&init.method==="PATCH"){
                const eventId=address.split("?")[0].split("/").at(-1);
                const fields=JSON.parse(init.body).fields;
                writes.push({eventId,fields});
                if(eventId===id&&!recovered)return json({error:detail+" "+token},403);
                return json({});
            }
            throw new Error("Unexpected synthetic provider route");
        });
        try{
            await worker.scheduled({cron:"0 * * * *"},env);
            if(reset){
                if(credentialFailure)assert.equal(exchanges,2,"stop after unconfirmed reset");
                assert.equal(writes.filter(w=>w.eventId===id).length,credentialFailure?0:1,"must not mark sent after failed reset");
                if(!credentialFailure)assert.deepEqual(writes[0].fields.sentTimezones,encode([]));
                assert.deepEqual(sends.map(m=>m.data.eventId),scenario==="reset-continue"?[secondId]:[]);
                assert.equal(queries.filter(q=>q==="devices").length,scenario==="reset-continue"?1:0);
                if(scenario==="reset-continue"){
                    assert.deepEqual(writes[1],{eventId:secondId,fields:fields({sentTimezones:[tz],status:"sent"})});
                }
                if(scenario==="reset-recovery"){
                    recovered=true;
                    await worker.scheduled({cron:"0 * * * *"},env);
                    assert.deepEqual(sends.map(m=>m.data.eventId),[id]);
                    assert.equal(writes.length,3);
                    assert.deepEqual(writes[1].fields.sentTimezones,encode([]));
                    assert.deepEqual(writes[2],{eventId:id,fields:fields({sentTimezones:[tz]})});
                }
            }else{
                assert.deepEqual(sends.map(m=>m.token),empty?[]:[goodToken]);
                assert.equal(writes.length,credentialFailure?0:1,"no automatic write retry");
                if(!credentialFailure)assert.deepEqual(writes[0],{eventId:id,fields:fields({sentTimezones:[tz],status:"sent"})});
            }
            const output=inspect(logs,{depth:8});
            assert.ok(output.includes("dispatchNotifications event failed"),"unconfirmed state must be visible as failure");
            assert.ok(output.includes(reset?"recurrence-reset":"delivery-state"),"state failure stage must be visible");
            for(const marker of [id,secondId,name,topic,detail,access,token,goodToken,deviceId,pkg,title,body,tz]){
                assert.ok(!output.includes(marker),"private marker in dispatch logs");
            }
        }finally{mock.restoreAll();mock.timers.reset();}
    });
}
