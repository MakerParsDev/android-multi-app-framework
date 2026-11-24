import assert from "node:assert/strict";
import { test, mock } from "node:test";
import { inspect } from "node:util";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { initializeApp, getApps, getApp, deleteApp } = require("firebase-admin/app");
const { getFirestore, Timestamp } = require("firebase-admin/firestore");
const { getMessaging } = require("firebase-admin/messaging");
const logger = require("firebase-functions/logger");
const { dispatchNotifications } = require("../lib/dispatchNotifications.js");
const now = new Date("2026-11-24T09:00:00Z");
const tz = "Europe/Istanbul";
const id = "synthetic-private-event-id", name = "synthetic-private-event-name";
const topic = "synthetic-private-topic", detail = "synthetic-private-provider-error";
const token = "synthetic-private-token", goodToken = "synthetic-private-valid-token";
const deviceId = "synthetic-private-device-id", pkg = "com.synthetic.private";
const title = "synthetic-private-title", body = "synthetic-private-body";
const markers = [id, name, topic, detail, token, goodToken, deviceId, pkg, title, body, tz];
const fixture = { type: "daily", name, topic, localDeliveryTime: "12:00", targetTimezones: [tz],
    packages: [pkg], title: {tr:title}, body: {tr:body}, status: "scheduled", sentTimezones: [] };
function snapshot(data) { return { exists:true, data:()=>data }; }
for (const scenario of ["success","no-devices","recurrence","event-error","list-error","continue-after-error","cleanup-query-error","cleanup-commit-error"]) {
    test("dispatch keeps delivery behavior with bounded diagnostics: "+scenario, async () => {
        const owned = getApps().length===0;
        if (owned) initializeApp({projectId:"demo-dispatch-safety"});
        const db=getFirestore(), messaging=getMessaging(), logs=[], updates=[], sent=[], deleted=[];
        const event = {...fixture,...(scenario==="recurrence"?{recurrence:"daily",sentTimezones:[tz],
            lastResetAt:Timestamp.fromMillis(now.getTime()-86400000)}:{})};
        const events = new Map([[id,event]]);
        if(scenario==="continue-after-error") events.set(id+"-next",{...fixture});
        const docs=[...events].map(([eventId,value])=>({id:eventId,data:()=>value}));
        const deviceRows=[{fcmToken:goodToken,locale:"tr-TR",packageName:pkg},
            {fcmToken:token,locale:"tr-TR",packageName:pkg},
            {fcmToken:"excluded-token",locale:"tr-TR",packageName:"com.other"}];
        let reads=0;
        const cleanupFailure=scenario.startsWith("cleanup-");
        mock.timers.enable({apis:["Date"],now});
        for(const level of ["info","warn","error"]) mock.method(logger,level,(...args)=>logs.push(args));
        mock.method(db,"collection",collection=>{
            if(collection==="scheduled_events") return {
                where:(field,op,value)=>({get:async()=>{
                    assert.deepEqual([field,op,value],["status","==","scheduled"]);
                    if(scenario==="list-error") throw new Error(detail+" "+token);
                    const scheduled=docs.filter(d=>events.get(d.id).status==="scheduled");
                    return {empty:scheduled.length===0,size:scheduled.length,docs:scheduled};
                }}),
                doc:eventId=>({id:eventId}),
            };
            assert.equal(collection,"devices");
            return {where:(field,op,value)=>{
                if(field==="fcmToken"){
                    assert.deepEqual([op,value],["in",[token]]);
                    return {get:async()=>{
                        if(scenario==="cleanup-query-error")throw new Error(detail+" "+token);
                        return {empty:false,size:1,forEach:cb=>cb({ref:{id:deviceId}})};
                    }};
                }
                assert.deepEqual([field,op,value],["timezone","in",[tz]]);
                return {where:(f,o,v)=>({get:async()=>{
                    assert.deepEqual([f,o,v],["notificationsEnabled","==",true]);
                    reads++;
                    if(scenario==="event-error" || (scenario==="continue-after-error"&&reads===1)) throw new Error(detail+" "+token);
                    const rows=scenario==="no-devices"?[]:deviceRows;
                    return {forEach:cb=>rows.forEach(data=>cb(snapshot(data)))};
                }})};
            }};
        });
        mock.method(db,"runTransaction",async fn=>fn({
            get:async ref=>snapshot(events.get(ref.id)),
            update:(ref,data)=>{updates.push({id:ref.id,data});events.set(ref.id,{...events.get(ref.id),...data});},
        }));
        mock.method(db,"batch",()=>({delete:ref=>deleted.push(ref.id),commit:async()=>{if(scenario==="cleanup-commit-error")throw new Error(detail+" "+deviceId);return [];}}));
        mock.method(messaging,"sendEach",async messages=>{
            sent.push(...messages);
            return {successCount:1,failureCount:1,responses:[{success:true},{success:false,error:{code:"messaging/registration-token-not-registered",message:detail}}]};
        });
        try{
            const res={status(code){this.code=code;return this;},send(){}};
            await dispatchNotifications({header:()=>undefined},res);
            assert.equal(res.code,scenario==="list-error"?500:200);
            const delivery=["success","recurrence","continue-after-error","cleanup-query-error","cleanup-commit-error"].includes(scenario);
            assert.deepEqual(sent.map(m=>m.token),delivery?[goodToken,token]:[]);
            for(const m of sent){
                assert.deepEqual(m.notification,{title,body});
                assert.deepEqual(m.data,{type:"daily",eventId:scenario==="continue-after-error"?id+"-next":id});
            }
            assert.deepEqual(deleted,delivery&&scenario!=="cleanup-query-error"?[deviceId]:[]);
            if(scenario==="recurrence"){
                assert.equal(updates.length,2);
                assert.deepEqual(updates[0].data.sentTimezones,[]);
                assert.equal(updates[0].data.lastResetAt.toMillis(),now.getTime());
                assert.deepEqual(updates[1].data,{sentTimezones:[tz]});
            }else if(delivery||scenario==="no-devices"){
                assert.deepEqual(updates,[{id:scenario==="continue-after-error"?id+"-next":id,data:{sentTimezones:[tz],status:"sent"}}]);
            }else assert.deepEqual(updates,[]);
            if(cleanupFailure){
                await dispatchNotifications({header:()=>undefined},res);
                assert.equal(res.code,200);
                assert.equal(sent.length,2,"confirmed delivery state prevents replay");
                assert.equal(updates.length,1);
                assert.equal(reads,1);
            }
            const output=inspect(logs,{depth:8});
            if(cleanupFailure)assert.ok(output.includes("Invalid token cleanup failed"),"cleanup failure must remain observable");
            for(const marker of markers) assert.ok(!output.includes(marker),"private marker in dispatch logs");
            assert.ok(logs.length>0);
            if(scenario==="list-error") assert.ok(output.includes("Scheduled notification dispatch failed"));
            if(scenario==="event-error"||scenario==="continue-after-error") assert.ok(output.includes("Scheduled event processing failed"));
            if(delivery) assert.ok(output.includes("successCount: 1")&&output.includes("failureCount: 1")&&output.includes("invalidTokenCount: 1"));
        }finally{
            mock.restoreAll();mock.timers.reset();if(owned)await deleteApp(getApp());
        }
    });
}
