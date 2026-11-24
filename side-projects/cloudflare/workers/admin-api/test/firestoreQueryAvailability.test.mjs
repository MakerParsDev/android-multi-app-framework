import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test, mock } from "node:test";
import { inspect } from "node:util";

const team = "synthetic-access.example.invalid";
const aud = "synthetic-query-aud";
const project = "demo-query-availability";
const email = "synthetic-admin@example.invalid";
const detail = "synthetic-private-provider-detail";
const access = "synthetic-private-oauth-token";
const pkg = "com.synthetic.private";
const key = generateKeyPairSync("rsa", { modulusLength: 2048 });
const encode = data => Buffer.from(JSON.stringify(data)).toString("base64url");
const unsigned = encode({alg:"RS256", kid:"test-key"})+"."+
    encode({iss:"https://"+team,aud:[aud],email,exp:Math.floor(Date.now()/1000)+3600});
const jwt = unsigned+"."+sign("RSA-SHA256",Buffer.from(unsigned),key.privateKey).toString("base64url");
const env = {ADMIN_ACCESS_TEAM_DOMAIN:team, ADMIN_ACCESS_AUD:aud, FIREBASE_PROJECT_ID:project,
    FIREBASE_SERVICE_ACCOUNT_JSON:JSON.stringify({client_email:"fixture@example.invalid",
        private_key:key.privateKey.export({type:"pkcs8",format:"pem"}),token_uri:"https://oauth2.googleapis.com/token"})};
const base = "https://firestore.googleapis.com/v1/projects/"+project+"/databases/(default)/documents";
const json = (data,status=200)=>Response.json(data,{status});
const unavailable = {error:"Firestore data unavailable. Try again later."};
function request(route, packages=[pkg]) {
    return new Request("https://worker.example.invalid/"+route,{method:"POST",
        headers:{"content-type":"application/json","Cf-Access-Jwt-Assertion":jwt},
        body:JSON.stringify({packages})});
}

for(const route of ["adminPreviewTargetDevices","adminListRecentDevices"]){
    for(const scenario of ["credentials","http","empty","quota"]){
        test("Firestore query availability: "+route+" "+scenario,async()=>{
            const {default:worker}=await import("../.test-dist/index.js?query="+route+scenario);
            const logs=[];let queries=0;let exchanges=0;let recovered=false;
            for(const level of ["info","warn","error","log"]) mock.method(console,level,(...args)=>logs.push(inspect(args,{depth:8})));
            mock.method(globalThis,"fetch",async(url)=>{
                const address=String(url);
                if(address==="https://"+team+"/cdn-cgi/access/certs") return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
                if(address==="https://oauth2.googleapis.com/token"){
                    exchanges++;
                    return scenario==="credentials"&&!recovered?json({error:detail},403):json({access_token:access,expires_in:3600});
                }
                if(address===base+":runQuery"){
                    queries++;
                    if(scenario==="quota")return json({error:detail},429);
                    if(scenario==="http"&&!recovered)return json({error:detail+" "+access},403);
                    return json([{readTime:"2026-11-24T07:00:00Z"}]);
                }
                throw new Error("Unexpected synthetic provider route");
            });
            try{
                const result=await worker.fetch(request(route),env);
                const payload=await result.json();
                const empty=route==="adminPreviewTargetDevices"?{total:0,byPackage:{[pkg]:0}}:{devices:[]};
                if(scenario==="empty"){
                    assert.equal(result.status,200);assert.deepEqual(payload,empty);assert.equal(queries,1);
                }else if(scenario==="quota"){
                    assert.equal(result.status,503);assert.equal(result.headers.get("retry-after"),"300");
                    const second=await worker.fetch(request(route),env);
                    assert.equal(second.status,503);assert.equal(queries,1);assert.equal(exchanges,1);
                }else{
                    assert.equal(result.status,502);assert.deepEqual(payload,unavailable);
                    assert.equal(queries,scenario==="credentials"?0:1);
                    recovered=true;
                    const second=await worker.fetch(request(route),env);
                    assert.equal(second.status,200);assert.deepEqual(await second.json(),empty);
                    assert.equal(queries,scenario==="credentials"?1:2);
                }
                for(const marker of [detail,access,jwt,email,pkg]){
                    assert.ok(!logs.join("\n").includes(marker),"private marker in query logs");
                    if(scenario!=="empty")assert.ok(!JSON.stringify(payload).includes(marker));
                }
            }finally{mock.restoreAll();}
        });
    }
}

test("Firestore query availability: target preview discards partial package counts",async()=>{
    const {default:worker}=await import("../.test-dist/index.js?query=partial-preview");
    const logs=[];let queries=0;
    mock.method(console,"error",(...args)=>logs.push(inspect(args,{depth:8})));
    mock.method(globalThis,"fetch",async(url,init)=>{
        const address=String(url);
        if(address==="https://"+team+"/cdn-cgi/access/certs")return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
        if(address==="https://oauth2.googleapis.com/token")return json({access_token:access,expires_in:3600});
        if(address===base+":runQuery"){
            queries++;
            const query=JSON.parse(init.body).structuredQuery;
            assert.equal(query.where.fieldFilter.value.stringValue,queries===1?pkg:"com.synthetic.second");
            return queries===1?json([{document:{name:base+"/devices/fixture",fields:{notificationsEnabled:{booleanValue:true}}}}]):json({error:detail},403);
        }
        throw new Error("Unexpected synthetic provider route");
    });
    try{
        const result=await worker.fetch(request("adminPreviewTargetDevices",[pkg,"com.synthetic.second"]),env);
        assert.equal(queries,2);assert.equal(result.status,502);assert.deepEqual(await result.json(),unavailable);
        assert.ok(!logs.join("\n").includes(detail));
    }finally{mock.restoreAll();}
});

const docId = "synthetic-private-installation";
const routes = [
    ["adminLookupDevice","devices/"+docId,{id:docId}],
    ["adminSaveScheduledEvent","scheduled_events/"+docId,{id:docId,isCreate:false,status:"paused",sentTimezones:[]}],
    ["sendTestNotification","devices/"+docId,{installationId:docId,title:"Synthetic"}],
    ["adPerformance","ad_performance_reports/latest",{type:"report"}],
    ["adminGetRevenueSummary","ad_performance_reports/latest",{}],
];
function documentRequest(route,body){
    return new Request("https://worker.example.invalid/"+route,{method:"POST",
        headers:{"content-type":"application/json","Cf-Access-Jwt-Assertion":jwt},
        body:JSON.stringify(body)});
}
for(const [route,path,body] of routes){
    for(const scenario of ["credentials","http","quota"]){
        test("Firestore document availability: "+route+" "+scenario,async()=>{
            const {default:worker}=await import("../.test-dist/index.js?document="+route+scenario);
            const calls=[],logs=[];
            for(const level of ["info","warn","error","log"])mock.method(console,level,(...args)=>logs.push(inspect(args,{depth:8})));
            mock.method(globalThis,"fetch",async(url,init={})=>{
                const address=String(url);
                if(address==="https://"+team+"/cdn-cgi/access/certs")return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
                if(address==="https://oauth2.googleapis.com/token"){
                    calls.push("oauth");
                    return scenario==="credentials"?json({error:detail},403):json({access_token:access,expires_in:3600});
                }
                if(address.startsWith(base+"/purchase_verifications?"))return json({documents:[]});
                if(address===base+"/"+path){
                    calls.push(init.method);
                    if(init.method==="PATCH")return json({});
                    assert.equal(init.method,"GET");
                    return json({error:detail+" "+docId+" "+access},scenario==="quota"?429:403);
                }
                if(address.includes("messages:send")){calls.push("fcm");return json({name:"unexpected"});}
                throw new Error("Unexpected synthetic provider route");
            });
            try{
                const result=await worker.fetch(documentRequest(route,body),env);
                assert.ok(!calls.includes("PATCH")&&!calls.includes("fcm"),"unavailable read must not write or send");
                assert.equal(result.status,scenario==="quota"?503:502);
                const payload=await result.json();
                assert.deepEqual(payload,scenario==="quota"?{error:"Firestore read quota exhausted. Try again later."}:unavailable);
                if(scenario==="quota")assert.equal(result.headers.get("retry-after"),"300");
                for(const marker of [detail,docId,access,jwt,email]){
                    assert.ok(!logs.join("\n").includes(marker));
                    assert.ok(!JSON.stringify(payload).includes(marker));
                }
            }finally{mock.restoreAll();}
        });
    }
}
test("Firestore document availability: explicit retry preserves scheduled event history",async()=>{
    const {default:worker}=await import("../.test-dist/index.js?document=save-recovery");
    let recovered=false;const writes=[];
    mock.method(console,"error",()=>{});
    mock.method(globalThis,"fetch",async(url,init={})=>{
        const address=String(url);
        if(address==="https://"+team+"/cdn-cgi/access/certs")return json({keys:[{...key.publicKey.export({format:"jwk"}),kid:"test-key"}]});
        if(address==="https://oauth2.googleapis.com/token")return json({access_token:access,expires_in:3600});
        if(address===base+"/scheduled_events/"+docId){
            if(init.method==="PATCH"){writes.push(JSON.parse(init.body).fields);return json({});}
            return recovered?json({fields:{
                createdAt:{timestampValue:"2026-01-01T00:00:00Z"},
                createdBy:{stringValue:"fixture-creator@example.invalid"},
                sentTimezones:{arrayValue:{values:[{stringValue:"Europe/Istanbul"}]}},
                lastResetAt:{timestampValue:"2026-11-23T00:00:00Z"},
                lastDispatchedAt:{timestampValue:"2026-11-23T09:00:00Z"},
            }}):json({error:detail},403);
        }
        throw new Error("Unexpected synthetic provider route");
    });
    try{
        const body={id:docId,isCreate:false,status:"paused",sentTimezones:[],createdBy:"forged"};
        const first=await worker.fetch(documentRequest("adminSaveScheduledEvent",body),env);
        assert.equal(first.status,502);assert.deepEqual(writes,[]);
        recovered=true;
        const second=await worker.fetch(documentRequest("adminSaveScheduledEvent",body),env);
        assert.equal(second.status,200);assert.equal(writes.length,1);
        assert.deepEqual(writes[0].sentTimezones,{arrayValue:{values:[{stringValue:"Europe/Istanbul"}]}});
        assert.equal(writes[0].createdBy.stringValue,"fixture-creator@example.invalid");
        assert.equal(writes[0].lastResetAt.stringValue,"2026-11-23T00:00:00Z");
        assert.equal(writes[0].lastDispatchedAt.stringValue,"2026-11-23T09:00:00Z");
        assert.equal(writes[0].status.stringValue,"paused");
    }finally{mock.restoreAll();}
});
