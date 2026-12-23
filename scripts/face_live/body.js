// rac body-live: your webcam drives a rigged character's whole body, hands and face. When the camera only shows
// your face, it does just the face. Everything runs in this browser tab.
import * as THREE from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {RoomEnvironment} from 'three/addons/environments/RoomEnvironment.js';
import {Body,Cloth,Steady,UP,place,pointOf,smoothstep,turn} from './solve.js';
import {GAZE,LIPS,MAP,TONGUE,flip} from './face.js';

const $=id=>document.getElementById(id),V=(x=0,y=0,z=0)=>new THREE.Vector3(x,y,z);
const status=(t,c='')=>{const s=$('status');if(s.textContent!==t)s.textContent=t;s.className=c};
const live=window.__body={ready:false,error:null,frames:0,mode:'face',ms:{}};
addEventListener('error',e=>{live.error=String(e.message||e)});addEventListener('unhandledrejection',e=>{live.error=String(e.reason)});
const q=new URLSearchParams(location.search);

// ------------------------------------------------------------------------------------------------ stage
const renderer=new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:q.has('test')});
renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.setSize(innerWidth,innerHeight);
renderer.toneMapping=THREE.NeutralToneMapping;renderer.toneMappingExposure=1.05;renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap;
$('stage').appendChild(renderer.domElement);
const scene=new THREE.Scene();scene.background=new THREE.Color('#262e37');
scene.environment=new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(),.04).texture;scene.environmentIntensity=.75;
const key=new THREE.DirectionalLight('#fff4e8',1.6);key.position.set(1.4,4.2,3.85);key.castShadow=true;key.shadow.mapSize.set(2048,2048);
Object.assign(key.shadow.camera,{left:-2.2,right:2.2,top:2.6,bottom:-1.5,near:.5,far:9});key.shadow.bias=-.0006;key.shadow.normalBias=.02;scene.add(key);
const fill=new THREE.DirectionalLight('#dfe8ff',.45);fill.position.set(-1.6,1.8,1.2);scene.add(fill);
const floor=new THREE.Mesh(new THREE.CircleGeometry(6,64),new THREE.ShadowMaterial({opacity:.35}));floor.rotation.x=-Math.PI/2;floor.receiveShadow=true;scene.add(floor);
const rings=new THREE.PolarGridHelper(2,8,4,64,'#3b4654','#333d49');rings.position.y=.001;scene.add(rings);
const camera=new THREE.PerspectiveCamera(20,innerWidth/innerHeight,.05,60);
const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;
addEventListener('resize',()=>{camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();renderer.setSize(innerWidth,innerHeight);aim(shot)});

// ------------------------------------------------------------------------------------------------ character
const rig=await (await fetch('./rig.json')).json();
const loader=new GLTFLoader();
const gltf=await loader.loadAsync('./character.glb',e=>{if(e.total)status(`Loading ${rig.character}… ${Math.round(e.loaded/e.total*100)}%`)})
 .catch(e=>{status('Could not load the character: '+e.message,'bad');throw e});
document.title=`${rig.character} · live body`;$('name').textContent=rig.character;
const nodes=new Map();for(const [o,ref] of gltf.parser.associations)if(ref&&ref.nodes!==undefined&&o.isObject3D&&!nodes.has(ref.nodes))nodes.set(ref.nodes,o);
const bones=Object.fromEntries(Object.entries(rig.bones).map(([n,i])=>[n,nodes.get(i)]));
scene.add(gltf.scene);gltf.scene.updateMatrixWorld(true);
// Every character faces the viewer, whichever way their file faces.
{const p=n=>bones[n].getWorldPosition(V()),across=p('thigh_l').sub(p('thigh_r')),ahead=V().crossVectors(across,UP);
 gltf.scene.rotation.y=-Math.atan2(ahead.x,ahead.z);gltf.scene.updateMatrixWorld(true)}
const morphs=[];const have=new Set();
gltf.scene.traverse(o=>{if(!o.isMesh)return;o.frustumCulled=false;const ink=o.material.type==='MeshBasicMaterial'||/ink|outline/i.test(o.material.name);o.castShadow=!ink;o.receiveShadow=!ink;
 // Teeth sit a hair behind the lips that press on them.
 if(/teeth/i.test(o.material.name)){o.material=o.material.clone();Object.assign(o.material,{polygonOffset:true,polygonOffsetFactor:2,polygonOffsetUnits:200})}
 if(o.morphTargetDictionary){morphs.push(o);for(const k in o.morphTargetDictionary)have.add(k)}});
const body=new Body(bones,gltf.scene),cloth=new Cloth(body),unit=body.unit;
live.body=body;live.cloth=cloth.chains.map(c=>c.names.length);live.shapes=have.size;live.THREE=THREE;

// ------------------------------------------------------------------------------------------------ the shot
const SHOTS={face:{y:body.H.head.y+.03*unit,tall:.42*unit},half:{y:body.H.head.y-.04*unit,tall:1.62*unit},full:{y:.62*body.height,tall:1.5*body.height}};
let shot='face',move=null;
const reach=s=>SHOTS[s].tall/2/Math.tan(THREE.MathUtils.degToRad(camera.fov/2))/Math.min(1,camera.aspect*1.05);
function aim(name,jump=false){shot=name;const to=V(0,SHOTS[name].y,name==='face'?body.H.head.z:0);
 const way=camera.position.clone().sub(controls.target);if(way.length()<1e-3||jump)way.set(0,0,1);
 move={t:jump?1:0,from:controls.target.clone(),to,a:way.length(),b:reach(name)};if(jump){controls.target.copy(to);camera.position.copy(to).addScaledVector(way.normalize(),move.b);move=null}}
aim('face',true);
function dolly(dt){if(!move)return;move.t=Math.min(1,move.t+dt/.9);const k=smoothstep(0,1,move.t),way=camera.position.clone().sub(controls.target).normalize();
 controls.target.lerpVectors(move.from,move.to,k);camera.position.copy(controls.target).addScaledVector(way,move.a+(move.b-move.a)*k);if(move.t>=1)move=null}
controls.addEventListener('start',()=>{move=null});

// ------------------------------------------------------------------------------------------------ controls
let mirror=true,want='auto',calib=null,raw={},tilt=new THREE.Quaternion(),lastUp=null;
$('mirror').onclick=()=>{mirror=!mirror;$('mirror').classList.toggle('on',mirror);$('seen').classList.toggle('flip',mirror);steady.clear()};
$('view').onclick=()=>aim(shot,true);
for(const b of $('modes').children)b.onclick=()=>{want=b.dataset.mode;for(const c of $('modes').children)c.classList.toggle('on',c===b)};
for(const id of ['smooth','gain'])$(id).addEventListener('input',()=>{$('v'+id).textContent=(+$(id).value).toFixed(2)});
$('calib').onclick=()=>{calib={...raw};if(lastUp)tilt.setFromUnitVectors(lastUp,UP);$('calib').classList.add('on')};
let tongueHeld=false,tongue=0;
addEventListener('keydown',e=>{if(e.code==='KeyT')tongueHeld=true});addEventListener('keyup',e=>{if(e.code==='KeyT')tongueHeld=false});addEventListener('blur',()=>{tongueHeld=false});
$('tongue').addEventListener('pointerdown',e=>{tongueHeld=true;$('tongue').setPointerCapture(e.pointerId)});
for(const n of ['pointerup','pointercancel'])$('tongue').addEventListener(n,()=>{tongueHeld=false});

// ------------------------------------------------------------------------------------------------ trackers
status('Starting the trackers…');
const vision=await import('./vendor/mediapipe/vision_bundle.mjs');
const fileset=await vision.FilesetResolver.forVisionTasks('./vendor/mediapipe/wasm');
async function tracker(kind,path,options){
 for(const delegate of ['GPU','CPU'])try{const t=await vision[kind].createFromOptions(fileset,{baseOptions:{modelAssetPath:path,delegate},runningMode:'VIDEO',...options});live[kind]=delegate;return t}
  catch(e){console.warn(kind,delegate,e)}
 throw new Error(`${kind} did not start`);
}
const faces=await tracker('FaceLandmarker','./model/face_landmarker.task',{numFaces:1,outputFaceBlendshapes:true,outputFacialTransformationMatrixes:true});
const poses=await tracker('PoseLandmarker','./model/pose_landmarker.task',{numPoses:1,minPosePresenceConfidence:.5,minTrackingConfidence:.5});
const hands=rig.hands?await tracker('HandLandmarker','./model/hand_landmarker.task',{numHands:2,minHandDetectionConfidence:.4,minHandPresenceConfidence:.4}):null;

const video=$('cam');
async function webcam(){status('Asking for the webcam…');
 try{video.srcObject=await navigator.mediaDevices.getUserMedia({video:{width:{ideal:1280},height:{ideal:720},frameRate:{ideal:60}},audio:false});await video.play()}
 catch(e){status('Webcam unavailable: '+e.message+'. You can still pick a video file.','bad')}}
$('file').onclick=()=>$('pick').click();
$('pick').onchange=async()=>{const f=$('pick').files[0];if(!f)return;for(const t of video.srcObject?.getTracks()||[])t.stop();
 video.srcObject=null;video.src=URL.createObjectURL(f);video.loop=true;await video.play();steady.clear();floorLine=null};
const canvas=(w,h)=>{const c=document.createElement('canvas');c.width=w;c.height=h;return[c,c.getContext('2d',{willReadFrequently:false})]};
const [faceTile,fctx]=canvas(384,384),[handTile,hctx]=canvas(512,256),seen=$('seen'),sctx=seen.getContext('2d');

// ------------------------------------------------------------------------------------------------ one camera frame
live.lead=.035;                                       // seconds ahead: about what reading the picture costs
const steady=new Map();
function calm(name,p,t,quick=1){let f=steady.get(name);if(!f)steady.set(name,f=new Steady());
 const s=+$('smooth').value;f.cutoff=(5*(1-s)+.5)*quick;f.speed=(9*(1-s)+1.5)*quick;return f.next(p,t)}
const trust={},fade=(n,to,dt,up=9,down=5)=>{const w=trust[n]??0;return trust[n]=w+(to-w)*(1-Math.exp(-dt*(to>w?up:down)))};
let reading={body:false,points:{},hips:0,legs:0,shift:0,rise:0,head:null,hands:{l:null,r:null}};
const owed={hands:0,face:0};
let mode='face',since=0,floorLine=null,floorSince=0,weights={};
const inside=p=>p.x>-.02&&p.x<1.02&&p.y>-.02&&p.y<1.02;

function choose(marks,dt){
 // Shoulders alone are what a face shot shows. An elbow or the hips in the picture means there is a body to follow.
 let see='face';
 if(marks){const ok=i=>inside(marks[i])&&marks[i].visibility>.6,shoulders=ok(11)||ok(12);
  const arms=ok(13)||ok(14),hip=ok(23)&&ok(24),knees=ok(25)&&ok(26);
  if(shoulders&&(arms||hip))see=knees&&hip?'full':'half'}
 if(want==='face')see='face';if(want==='body'&&see==='face'&&marks)see='half';
 if(see===mode)since=0;else if((since+=dt)>(see==='face'?.8:.45)){mode=see;since=0;aim(mode)}
}

let fresh=true;const onPicture=()=>{fresh=true;video.requestVideoFrameCallback(onPicture)};if(video.requestVideoFrameCallback)onPicture();
function track(){
 requestAnimationFrame(track);
 // One reading per new camera picture: reading the same one twice only slows the next.
 if(video.readyState<2||!(fresh||live.again))return;fresh=!video.requestVideoFrameCallback;
 const now=performance.now(),t=now/1000,dt=Math.min(.2,Math.max(.001,t-(track.t||t-.033)));track.t=t;live.frames++;
 const W=video.videoWidth,H=video.videoHeight;
 const h=Math.round(480*H/W);if(seen.height!==h)seen.height=h;sctx.drawImage(video,0,0,480,h);
 let mark=now;const lap=n=>{const x=performance.now();live.ms[n]=(live.ms[n]??0)*.9+(x-mark)*.1;mark=x};
 const got=want==='face'?null:poses.detectForVideo(video,now);lap('body');
 const marks=got?.landmarks?.[0]||null,world=got?.worldLandmarks?.[0]||null;
 choose(marks,dt);live.mode=mode;live.marks=marks&&{at:video.currentTime,p:marks.map(m=>[m.x*W,m.y*H,m.visibility])};
 // Pixels a metre: how large your body is in the picture against its size in metres.
 let scale=0;if(world){let a=0,b=0;const ids=[11,12,23,24,...(mode==='full'?[25,26,27,28]:[])],m=[0,0,0,0];
  for(const i of ids){m[0]+=marks[i].x*W;m[1]+=marks[i].y*H;m[2]+=world[i].x;m[3]+=world[i].y}for(let k=0;k<4;k++)m[k]/=ids.length;
  for(const i of ids){a+=(marks[i].x*W-m[0])**2+(marks[i].y*H-m[1])**2;b+=(world[i].x-m[2])**2+(world[i].y-m[3])**2}scale=Math.sqrt(a/Math.max(b,1e-6))}
 bodyFrom(marks,world,scale,W,H,t,dt);
 // The body is read every camera frame; hands and face take turns, which halves the wait.
 owed.hands+=dt;owed.face+=dt;const face=mode==='face'||!hands||(live.frames&1);
 if(face){faceFrom(marks,scale,W,H,t,Math.min(.2,owed.face),now);owed.face=0;lap('face')}
 else{handsFrom(marks,scale,W,H,t,Math.min(.2,owed.hands),now);owed.hands=0;lap('hands')}
 look(marks,h);
 const spot=mode==='face'?'Following your face':mode==='half'?'Following your upper body':'Following your whole body';
 status(live.face||marks?spot:'Looking for you…',live.face||marks?'ok':'');
}

function bodyFrom(marks,world,scale,W,H,t,dt){
 const on=mode!=='face'&&!!world,r=reading,vis=i=>marks?smoothstep(.35,.7,marks[i].visibility)*(inside(marks[i])?1:0):0;
 if(on){
  // The picture says where a joint is across and up; the tracker's 3D guess can disagree with it by ten degrees, so
  // that one only says how near or far.
  const cx=(marks[23].x+marks[24].x)/2*W,cy=(marks[23].y+marks[24].y)/2*H;
  const p=i=>place(scale>0?{x:(marks[i].x*W-cx)/scale,y:(marks[i].y*H-cy)/scale,z:world[i].z}:world[i],mirror).applyQuaternion(tilt);
  lastUp=p(11).add(p(12)).sub(p(23)).sub(p(24)).normalize().applyQuaternion(tilt.clone().invert());
  for(const s of 'lr')for(const n of ['shoulder','elbow','wrist','pinky','index','hip','knee','ankle','heel','toe']){
   const i=pointOf(n,s,mirror);const q=calm(`${n}_${s}`,p(i),t);const go=steady.get(`${n}_${s}`).v;q.addScaledVector(go,live.lead*smoothstep(.3,1.2,go.length()));r.points[`${n}_${s}`]={p:q,v:steady.get(`${n}_${s}`).v.length(),c:fade(`${n}_${s}`,vis(i),dt)}}
  r.body=true;
 }else for(const k in r.points)r.points[k].c=fade(k,0,dt);
 r.hips=fade('hips',on?Math.min(vis(23),vis(24)):0,dt);r.legs=fade('legs',on&&mode==='full'?1:0,dt);
 // Where you stand across the picture, and how far off the floor you are, read from the picture itself.
 let shift=0,rise=0;
 if(on&&mode==='full'&&scale>0){
  shift=THREE.MathUtils.clamp(((marks[23].x+marks[24].x)/2-.5)*W/scale*(mirror?-1:1),-1.3,1.3);
  const feet=[27,28,29,30,31,32];
  if(feet.every(i=>marks[i].visibility>.4&&marks[i].y<1.01)){
   const low=Math.max(...feet.map(i=>marks[i].y))*H;
   if(floorLine===null||low>floorLine){floorLine=floorLine===null?low:floorLine+(low-floorLine)*.5;floorSince=0}
   const up=(floorLine-low)/scale;floorSince=up>.03?floorSince+dt:0;
   if(floorSince>.75)floorLine+=(low-floorLine)*(1-Math.exp(-dt*6));      // you stepped back, you are not floating
   rise=Math.max(0,up-.035);
  }
 }else floorLine=null;
 r.shift=calm('shift',V(shift),t,.6).x;r.rise=Math.max(0,calm('rise',V(rise),t,2.5).x);live.rise=r.rise;live.shift=r.shift;
}

function handsFrom(marks,scale,W,H,t,dt,now){
 const found={l:null,r:null},tiles=[];
 if(hands&&marks&&mode!=='face'&&scale>0){
  hctx.fillStyle='#000';hctx.fillRect(0,0,512,256);
  'lr'.split('').forEach((s,k)=>{const w=marks[pointOf('wrist',s,mirror)],a=marks[pointOf('index',s,mirror)],b=marks[pointOf('pinky',s,mirror)];
   if(w.visibility<.5||!inside(w))return;const side=Math.max(48,.36*scale),x=((a.x+b.x)/2*1.3-w.x*.3)*W-side/2,y=((a.y+b.y)/2*1.3-w.y*.3)*H-side/2;
   hctx.save();hctx.beginPath();hctx.rect(k*256,0,256,256);hctx.clip();hctx.drawImage(video,x,y,side,side,k*256,0,256,256);hctx.restore();tiles.push([s,k,x,y,side])});
  if(tiles.length){const out=hands.detectForVideo(handTile,now);
   out.landmarks.forEach((lm,i)=>{const k=lm.reduce((n,p)=>n+p.x,0)/lm.length<.5?0:1,tile=tiles.find(x=>x[1]===k);
    if(tile&&!found[tile[0]])found[tile[0]]={world:out.worldLandmarks[i],lm,tile}})}
 }
 live.hands=0;live.handMarks=[];
 for(const s of 'lr'){const f=found[s],c=fade('hand_'+s,f?1:0,dt,8,4);
  if(f){live.hands++;live.handMarks.push(f.lm.map(p=>[(f.tile[2]+(p.x*2-f.tile[1])*f.tile[4])/W,(f.tile[3]+p.y*f.tile[4])/H]));
   reading.hands[s]={p:f.world.map((p,i)=>calm(`h${s}${i}`,place(p,mirror).applyQuaternion(tilt),t,1.3)),c}}
  else if(reading.hands[s])reading.hands[s].c=c<.02?0:c}
}

const M=new THREE.Matrix4(),E=new THREE.Euler();
function faceFrom(marks,scale,W,H,t,dt,now){
 // Far away your face is a few dozen pixels, too small for the face tracker to find, so it gets a close-up.
 let input=video,size=H;
 if(marks&&mode!=='face'){const ears=[7,8].map(i=>marks[i]),cx=(marks[0].x+ears[0].x+ears[1].x)/3*W,cy=(marks[0].y+ears[0].y+ears[1].y)/3*H;
  size=Math.max(40,.36*scale,Math.hypot((ears[0].x-ears[1].x)*W,(ears[0].y-ears[1].y)*H)*2.3);
  if(size<H*.8){fctx.fillStyle='#000';fctx.fillRect(0,0,384,384);fctx.imageSmoothingQuality='high';fctx.drawImage(video,cx-size/2,cy-size/2,size,size,0,0,384,384);input=faceTile}}
 const r=faces.detectForVideo(input,now),shapes=r.faceBlendshapes?.[0]?.categories;live.face=!!shapes;live.facePixels=Math.round(size);
 // Below about 90 pixels an expression is guesswork: keep the head turn, let the face relax.
 const sure=fade('face',shapes?(input===video?1:smoothstep(55,110,size)):0,dt);
 if(shapes){
  raw={};for(const c of shapes)raw[c.categoryName]=c.score;
  const target={},gain=+$('gain').value,a=Math.pow(Math.min(.9,+$('smooth').value),dt*30);
  for(const [k,score] of Object.entries(raw)){
   const c0=calib?.[k]||0,w=calib?Math.max(0,(score-c0)/Math.max(1-c0,.2)):score;
   if(have.has(k)){const n=mirror?k.replace(/Left|Right/,s=>s==='Left'?'Right':'Left'):k;target[n]=Math.min(w*gain,1);continue}
   for(let n of MAP[k]||[]){if(mirror)n=flip(n);const g=GAZE.test(n);target[n]=Math.max(target[n]||0,Math.min(w*(g?1:gain),g||LIPS.test(n)?1:1.25))}
  }
  for(const n of new Set([...Object.keys(target),...Object.keys(weights)]))weights[n]=(weights[n]||0)*a+(target[n]||0)*sure*(1-a);
 }else for(const n in weights)weights[n]*=1-Math.min(1,dt*4);
 let head=null;
 if(r.facialTransformationMatrixes?.length){
  M.fromArray(r.facialTransformationMatrixes[0].data);E.setFromRotationMatrix(M,'YXZ');
  head=new THREE.Quaternion().setFromEuler(new THREE.Euler(E.x*.9,(mirror?-1:1)*E.y*.9,(mirror?-1:1)*E.z*.9,'YXZ'));
 }else if(marks&&mode!=='face'&&reading.body){
  // Turned away from the camera: ears and nose still say where the head points.
  const w=got3(marks);if(w)head=w;
 }
 const c=fade('head',head?1:0,dt,8,3);
 if(head){if(reading.head){head=reading.head.q.clone().slerp(head,1-Math.exp(-dt*(4+22*(1-$('smooth').value))))}reading.head={q:head,c}}
 else if(reading.head)reading.head.c=c;
}
let worldNow=null;
function got3(marks){
 const w=worldNow;if(!w||marks[0].visibility<.3)return null;const p=i=>place(w[i],mirror).applyQuaternion(tilt),l=p(pointOf('ear','l',mirror)),r=p(pointOf('ear','r',mirror));
 const across=l.clone().sub(r),ahead=p(0).sub(l.add(r).multiplyScalar(.5));if(across.length()<.03||ahead.length()<.03)return null;
 return turn(V(1,0,0),V(0,-.35,1),across,ahead);
}
const detect=poses.detectForVideo.bind(poses);poses.detectForVideo=(...a)=>{const r=detect(...a);worldNow=r.worldLandmarks?.[0]||null;return r};

// What the camera sees, with the points it is following.
const LINES=[[11,12],[11,13],[13,15],[12,14],[14,16],[11,23],[12,24],[23,24],[23,25],[25,27],[24,26],[26,28],[27,31],[28,32]];
function look(marks,h){
 if(!marks||mode==='face')return;sctx.strokeStyle='#d6a860';sctx.fillStyle='#ece6da';sctx.lineWidth=2.5;
 for(const [a,b] of LINES)if(marks[a].visibility>.5&&marks[b].visibility>.5){sctx.beginPath();sctx.moveTo(marks[a].x*480,marks[a].y*h);sctx.lineTo(marks[b].x*480,marks[b].y*h);sctx.stroke()}
 for(const hand of live.handMarks||[])for(const [x,y] of hand)sctx.fillRect(x*480-1,y*h-1,2,2);
}

// ------------------------------------------------------------------------------------------------ every screen frame
function shapes(){
 const t=tongueHeld?1:0;tongue+=(t-tongue)*.25;$('tongue').classList.toggle('on',tongueHeld);
 for(const m of morphs){const d=m.morphTargetDictionary,inf=m.morphTargetInfluences;
  for(const k in d)inf[d[k]]=0;for(const n in weights)if(n in d)inf[d[n]]=weights[n];
  if('rest_neutral' in d)inf[d.rest_neutral]=.75;
  if(tongue>.01)for(const n in TONGUE)if(n in d)inf[d[n]]=Math.max(inf[d[n]],TONGUE[n]*tongue)}
}
const clock=new THREE.Clock();
function draw(dt){body.solve(reading,dt);cloth.step(dt);body.apply();shapes();dolly(dt);controls.update();renderer.render(scene,camera)}
// The trackers need the graphics card too: 72 pictures a second at most, and shadows on every third.
let drawn=0,count=0;renderer.shadowMap.autoUpdate=false;
renderer.setAnimationLoop(now=>{if(now-drawn<12.5)return;drawn=now;if(count++%3===0)renderer.shadowMap.needsUpdate=true;draw(Math.min(.05,clock.getDelta()))});
live.weights=()=>weights;live.scene=scene;live.reading=()=>reading;live.aim=aim;live.camera=camera;live.controls=controls;live.video=video;
status('Ready','ok');live.ready=true;
if(!q.has('test'))await webcam();
track();
