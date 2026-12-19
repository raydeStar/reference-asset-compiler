// rac face-live: MediaPipe Face Landmarker (52 ARKit-style blendshapes + head pose) drives the
// GNM OpenXR morph targets rac face-rig baked into face.glb. Runs entirely in this browser tab.
//   ?pose=jaw_drop:1,lip_corner_puller_l:.8   static weights, no webcam (review renders)
//   ?yaw=20&pitch=-5&roll=0                   static head pose in degrees, with ?pose
//   ?view=front|three|side                    camera preset
import * as THREE from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {RoomEnvironment} from 'three/addons/environments/RoomEnvironment.js';

const q=new URLSearchParams(location.search);
const $=id=>document.getElementById(id);
const status=(t,c='')=>{const s=$('status');s.textContent=t;s.className=c};
window.__face={masked:()=>masked,ready:false,error:null,frames:0,face:false};
window.addEventListener('error',e=>{window.__face.error=String(e.message||e)});

// ARKit-style names from MediaPipe -> OpenXR (XR_ANDROID_face_tracking) names, subject's own sides.
const MAP={
 browDownLeft:['brow_lowerer_l'],browDownRight:['brow_lowerer_r'],browInnerUp:['inner_brow_raiser_l','inner_brow_raiser_r'],
 browOuterUpLeft:['outer_brow_raiser_l'],browOuterUpRight:['outer_brow_raiser_r'],cheekPuff:['cheek_puff_l','cheek_puff_r'],
 cheekSquintLeft:['cheek_raiser_l'],cheekSquintRight:['cheek_raiser_r'],eyeBlinkLeft:['eyes_closed_l'],eyeBlinkRight:['eyes_closed_r'],
 eyeLookDownLeft:['eyes_look_down_l'],eyeLookDownRight:['eyes_look_down_r'],eyeLookUpLeft:['eyes_look_up_l'],eyeLookUpRight:['eyes_look_up_r'],
 eyeLookInLeft:['eyes_look_right_l'],eyeLookInRight:['eyes_look_left_r'],eyeLookOutLeft:['eyes_look_left_l'],eyeLookOutRight:['eyes_look_right_r'],
 eyeSquintLeft:['lid_tightener_l'],eyeSquintRight:['lid_tightener_r'],eyeWideLeft:['upper_lid_raiser_l'],eyeWideRight:['upper_lid_raiser_r'],
 jawForward:['jaw_thrust'],jawLeft:['jaw_sideways_left'],jawRight:['jaw_sideways_right'],jawOpen:['jaw_drop'],mouthClose:['lips_toward'],
 mouthDimpleLeft:['dimpler_l'],mouthDimpleRight:['dimpler_r'],mouthFrownLeft:['lip_corner_depressor_l'],mouthFrownRight:['lip_corner_depressor_r'],
 mouthFunnel:['lip_funneler_lb','lip_funneler_lt','lip_funneler_rb','lip_funneler_rt'],mouthLeft:['mouth_left'],mouthRight:['mouth_right'],
 mouthLowerDownLeft:['lower_lip_depressor_l'],mouthLowerDownRight:['lower_lip_depressor_r'],mouthPressLeft:['lip_pressor_l'],mouthPressRight:['lip_pressor_r'],
 mouthPucker:['lip_pucker_l','lip_pucker_r'],mouthRollLower:['lip_suck_lb','lip_suck_rb'],mouthRollUpper:['lip_suck_lt','lip_suck_rt'],
 mouthShrugLower:['chin_raiser_b'],mouthShrugUpper:['chin_raiser_t'],mouthSmileLeft:['lip_corner_puller_l'],mouthSmileRight:['lip_corner_puller_r'],
 mouthStretchLeft:['lip_stretcher_l'],mouthStretchRight:['lip_stretcher_r'],mouthUpperUpLeft:['upper_lip_raiser_l'],mouthUpperUpRight:['upper_lip_raiser_r'],
 noseSneerLeft:['nose_wrinkler_l'],noseSneerRight:['nose_wrinkler_r'],tongueOut:['tongue_out'],
};
// Mirror: his left follows your right, like a mirror image.
const flip=n=>n.replace(/_(l|r)$/,(m,s)=>s==='l'?'_r':'_l').replace(/_(l|r)([bt])$/,(m,s,t)=>(s==='l'?'_r':'_l')+t)
 .replace(/left|right/g,w=>w==='left'?'right':'left');
const GAZE=/^eyes_look_/;
// Lip shapes past full strength press the lips through the teeth (teethcheck.py), so they stop at 1.
const LIPS=/^(lip|lips_|mouth_|lower_lip|upper_lip)/;

// Scene: Framewright-like studio light, no light baked into the asset.
const renderer=new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:true,stencil:true});
renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.setSize(innerWidth,innerHeight);
renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.NeutralToneMapping;renderer.toneMappingExposure=1.05;
$('stage').appendChild(renderer.domElement);
const scene=new THREE.Scene();scene.background=new THREE.Color('#262e37');
scene.environment=new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(),.04).texture;scene.environmentIntensity=.75;
const key=new THREE.DirectionalLight('#fff4e8',1.6);key.position.set(.8,2.4,2.2);scene.add(key);
const fill=new THREE.DirectionalLight('#dfe8ff',.45);fill.position.set(-1.6,1.8,1.2);scene.add(fill);
const camera=new THREE.PerspectiveCamera(20,innerWidth/innerHeight,.01,50);
const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;
const VIEWS={front:[0,0],three:[-.57,0],side:[-1.5708,0]};
function setView(name='front'){
 const [yaw]=VIEWS[name]||VIEWS.front,t=new THREE.Vector3(...(rigInfo?rigInfo.view_target:[0,1.6,0])),dist=.78;
 controls.target.copy(t);camera.position.set(t.x+dist*Math.sin(-yaw),t.y+.01,t.z+dist*Math.cos(yaw));controls.update();
}
addEventListener('resize',()=>{camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();renderer.setSize(innerWidth,innerHeight)});

// Head: a two-bone skeleton (neck pivot, head pivot) skinned by height over every head part, so the
// whole head turns with yours while the collar and body stay put.
let HEAD_PARTS=[];
const morphMeshes=[];let headBone,neckBone,rigInfo;
const smoothstep=(a,b,x)=>{const t=Math.min(Math.max((x-a)/(b-a),0),1);return t*t*(3-2*t)};
// GLTFLoader turns spaces in node names into underscores and may add _1, _2 for duplicates.
const san=n=>n.replace(/\s/g,'_');let PARTS=new Set();
function partOf(o){for(let p=o;p;p=p.parent){const n=(p.name||'').replace(/_\|_ink_outline$/,'');if(PARTS.has(n)||PARTS.has(n.replace(/_\d+$/,'')))return n}return null}

function skinHead(root){
 const pivotH=new THREE.Vector3(...rigInfo.head_pivot),pivotN=new THREE.Vector3(...rigInfo.neck_pivot);
 const base=new THREE.Bone();neckBone=new THREE.Bone();headBone=new THREE.Bone();
 neckBone.position.copy(pivotN);headBone.position.copy(pivotH).sub(pivotN);base.add(neckBone);neckBone.add(headBone);
 scene.add(base);base.updateMatrixWorld(true);
 const skeleton=new THREE.Skeleton([base,neckBone,headBone]);
 const meshes=[];root.traverse(o=>{if(o.isMesh&&partOf(o))meshes.push(o)});
 root.updateMatrixWorld(true);
 const v=new THREE.Vector3();
 for(const m of meshes){
  const g=m.geometry,pos=g.attributes.position,n=pos.count,si=new Uint16Array(n*4),sw=new Float32Array(n*4);
  for(let i=0;i<n;i++){
   v.fromBufferAttribute(pos,i).applyMatrix4(m.matrixWorld);
   const h=smoothstep(...rigInfo.head_weights.head,v.y),k=smoothstep(...rigInfo.head_weights.neck,v.y)*(1-h);
   si.set([0,1,2,0],i*4);sw.set([1-h-k,k,h,0],i*4);
  }
  g.setAttribute('skinIndex',new THREE.Uint16BufferAttribute(si,4));g.setAttribute('skinWeight',new THREE.Float32BufferAttribute(sw,4));
  const s=new THREE.SkinnedMesh(g,m.material);s.name=m.name;s.renderOrder=m.renderOrder;s.position.copy(m.position);s.quaternion.copy(m.quaternion);s.scale.copy(m.scale);
  s.frustumCulled=false;
  if(m.morphTargetInfluences){s.morphTargetInfluences=m.morphTargetInfluences;s.morphTargetDictionary=m.morphTargetDictionary}
  const parent=m.parent;parent.add(s);for(const c of [...m.children])s.add(c);parent.remove(m);
  s.updateMatrixWorld(true);s.bind(skeleton,s.matrixWorld);
 }
}

let weights={},target={},calib=null,mirror=true,swap=false;
// MediaPipe reports no tongue. Hold T or the Tongue button. At full hold the tongue is out 1.7 and
// down 0.6 with the jaw at least 0.5 (face_tongue.POSE): out alone reads as an open mouth from the
// front. With rac face-live --python, GNM's landmark model also reads the tongue from the camera (tcam below).
const TONGUE={tongue_out:1.7,tongue_down:.6,jaw_drop:.5};
let tongue=0,tongueKey=false,tonguePress=false;
const isT=e=>e.code==='KeyT'||e.key==='t'||e.key==='T';
addEventListener('keydown',e=>{if(isT(e))tongueKey=true});
addEventListener('keyup',e=>{if(isT(e))tongueKey=false});
addEventListener('blur',()=>{tongueKey=tonguePress=false});
const tongueButton=$('tongue');
if(tongueButton){
 tongueButton.addEventListener('pointerdown',e=>{tonguePress=true;tongueButton.setPointerCapture(e.pointerId)});
 for(const ev of ['pointerup','pointercancel','lostpointercapture'])tongueButton.addEventListener(ev,()=>{tonguePress=false});
}
// Tongue camera (rac face-live --python): the server runs GNM's GLR landmarks on a crop of each
// face, about 20 a second, and answers with tongue weights (face_tongue.py). They ease in here.
const tcam={state:'off',reason:'',busy:false,last:0,sent:0,failed:0,level:0,target:{},w:{},at:0};
window.__face.tongue=tcam;
function apply(){
 for(const m of morphMeshes){
  const d=m.morphTargetDictionary,inf=m.morphTargetInfluences;
  for(const k in d)inf[d[k]]=0;
  for(const [n,w] of Object.entries(weights))if(n in d)inf[d[n]]=w;
  if('rest_neutral' in d)inf[d.rest_neutral]=1-(+$('smirk').value);
  if(tongue>.01)for(const [n,w] of Object.entries(TONGUE))if(n in d)inf[d[n]]=Math.max(inf[d[n]],w*tongue);
  for(const [n,w] of Object.entries(tcam.w))if(n in d&&w>.001)inf[d[n]]=Math.max(inf[d[n]],w);
 }
}
function setHead(yaw,pitch,roll){
 if(!headBone)return;const s=+$('head').value;
 const e=new THREE.Euler(pitch*s*.65,yaw*s*.65,roll*s*.65,'YXZ'),f=new THREE.Euler(pitch*s*.35,yaw*s*.35,roll*s*.35,'YXZ');
 headBone.quaternion.setFromEuler(e);neckBone.quaternion.setFromEuler(f);
}

const loader=new GLTFLoader();
const gltf=await loader.loadAsync('./face.glb',e=>{if(e.total)status(`Loading the face rig… ${Math.round(e.loaded/e.total*100)}%`)}).catch(e=>{status('Could not load the face rig: '+e.message,'bad');throw e});
rigInfo=gltf.parser.json.extras.rac_face_rig;
HEAD_PARTS=rigInfo.head_parts;PARTS=new Set(HEAD_PARTS.map(san));
document.title=`${rigInfo.character} · live face`;$('name').textContent=rigInfo.character;
if(rigInfo.rest_label)$('restlabel').textContent=rigInfo.rest_label;
scene.add(gltf.scene);
// Mouth mask: the skin's mouth-bag triangles mark the stencil, and the teeth draw only there, so
// a lip pressed onto the teeth covers them instead of the teeth showing through. ?mask=0 disables.
function maskMouth(root,info){
 const mm=info.mouth_mask,em=info.eye_mask;
 if(!mm||q.get('mask')==='0')return false;let skin=null;const inner={},tongue=[];
 const want=new Map([...mm.teeth.map(n=>[san(n),1]),...(em?em.eyes.map(n=>[san(n),2]):[])]);
 root.traverse(o=>{if(!o.isMesh)return;const n=o.name.replace(/_\d+$/,'');
  if(n===san(mm.node))skin=o;else if(want.has(n))(inner[want.get(n)]??=[]).push(o);else if(n==='Tongue')tongue.push(o)});
 if(!skin||!inner[1])return false;
 const g=skin.geometry,base=skin.material;g.clearGroups();g.addGroup(0,mm.first,0);
 const marker=ref=>{const m=base.clone();Object.assign(m,{stencilWrite:true,stencilRef:ref,stencilFunc:THREE.AlwaysStencilFunc,stencilZPass:THREE.ReplaceStencilOp});return m};
 const mats=[base,marker(1)];g.addGroup(mm.first,mm.count,1);
 if(em&&inner[2]){mats.push(marker(2));g.addGroup(em.first,em.count,2)}
 skin.material=mats;skin.renderOrder=-2;for(const t of tongue)t.renderOrder=-1;
 for(const [ref,list] of Object.entries(inner))for(const t of list){t.material=t.material.clone();
  Object.assign(t.material,{stencilWrite:true,stencilRef:+ref,stencilFunc:THREE.EqualStencilFunc,stencilZPass:THREE.KeepStencilOp});t.renderOrder=0}
 return true}
const masked=maskMouth(gltf.scene,rigInfo);
gltf.scene.traverse(o=>{if(o.isMesh&&o.morphTargetDictionary)morphMeshes.push(o)});
skinHead(gltf.scene);
morphMeshes.length=0;gltf.scene.traverse(o=>{if(o.morphTargetDictionary&&o.morphTargetInfluences)morphMeshes.push(o)});
setView(q.get('view')||'front');
const names=new Set();for(const m of morphMeshes)for(const k in m.morphTargetDictionary)names.add(k);
// A head built from GNM's neutral pose has no sculpted expression to relax.
if(!names.has('rest_neutral')){$('smirk').style.display='none';$('restlabel').parentElement.style.display='none'}
window.__face.targets=[...names].sort();window.__face.meshes=morphMeshes.map(m=>m.name);

for(const [id,fmt] of [['gain',2],['smooth',2],['smirk',2],['head',2],['tsens',2]])$(id).addEventListener('input',()=>{$('v'+id).textContent=(+$(id).value).toFixed(fmt);apply()});
$('mirror').onclick=()=>{mirror=!mirror;$('mirror').classList.toggle('on',mirror)};
$('swap').onclick=()=>{swap=!swap;$('swap').classList.toggle('on',swap)};
$('view').onclick=()=>setView('front');

function bars(){
 const top=Object.entries(weights).filter(([n,w])=>w>.04).sort((a,b)=>b[1]-a[1]).slice(0,10);
 $('bars').innerHTML='<div style="color:var(--gold);margin-bottom:4px">Strongest controls</div>'+(top.map(([n,w])=>`<div class="bar"><b>${n}</b><i style="width:${Math.round(Math.min(w,1)*70)}px"></i></div>`).join('')||'<div style="color:var(--muted)">neutral</div>');
}

// rac face-live --unreal: the same weights (and the held tongue) go to a game review's play session, about 30 a
// second, through this page's own server (it passes them on over UDP on this machine).
let relay=null,relayBusy=false,relayLast=0;
function sendRelay(){
 if(!relay||relayBusy)return;const now=performance.now();if(now-relayLast<33)return;relayLast=now;relayBusy=true;
 const w={};for(const [n,v] of Object.entries(weights))if(v>.001)w[n]=+v.toFixed(3);
 if(tongue>.01)for(const [n,v] of Object.entries(TONGUE))w[n]=Math.max(w[n]||0,+(v*tongue).toFixed(3));
 for(const [n,v] of Object.entries(tcam.w))if(v>.001)w[n]=Math.max(w[n]||0,+v.toFixed(3));
 fetch('./live',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({w})})
  .then(r=>{relay.sent++;if(!r.ok)relay.failed++}).catch(()=>{relay.failed++}).finally(()=>{relayBusy=false});
}
if(!q.has('pose'))fetch('./relay').then(r=>r.ok?r.json():null).then(j=>{if(!j)return;relay={...j,sent:0,failed:0};
 window.__face.relay=relay;const el=$('relay');if(el){el.style.display='';el.textContent=`Sending to Unreal (UDP ${j.port}). Keep this window visible: a hidden tab stops tracking.`}}).catch(()=>{});

function showTongue(){
 const el=$('tonguecam');if(!el)return;const on=tcam.state==='ready';el.style.display='';
 for(const id of ['tsens','tsenslabel'])$(id).style.display=on?'':'none';
 el.textContent=on?`Tongue camera on (GNM landmarks) · ${tcam.level.toFixed(2)}`:tcam.state==='starting'?
  'Tongue camera starting (loading GNM)…':`Tongue camera off: ${tcam.reason}`;
}
async function pollTongue(){
 try{const j=await (await fetch('./tongue')).json();tcam.state=j.state;tcam.reason=j.reason||''}catch(e){tcam.state='off'}
 showTongue();if(tcam.state==='starting')setTimeout(pollTongue,1000);
}
// Raw RGB, not JPEG: a canvas JPEG encode can take a second while the tracker keeps the page busy.
const tcanvas=document.createElement('canvas'),tctx=tcanvas.getContext('2d',{willReadFrequently:true});
function sendTongue(video,lm){
 const now=performance.now();if(tcam.state!=='ready'||tcam.busy||now-tcam.last<50)return;
 const W=video.videoWidth,H=video.videoHeight;let x0=1,y0=1,x1=0,y1=0;
 for(const p of lm){x0=Math.min(x0,p.x);x1=Math.max(x1,p.x);y0=Math.min(y0,p.y);y1=Math.max(y1,p.y)}
 x0*=W;x1*=W;y0*=H;y1*=H;if(x1-x0<20||y1-y0<20)return;
 // A square around MediaPipe's face box, at most 448 px (GLR's own input size); outside the frame is black.
 const side=Math.max(x1-x0,y1-y0)*1.8,ox=(x0+x1-side)/2,oy=(y0+y1-side)/2,N=Math.min(448,Math.round(side)),s=N/side;
 if(tcanvas.width!==N)tcanvas.width=tcanvas.height=N;
 tctx.fillStyle='#000';tctx.fillRect(0,0,N,N);tctx.drawImage(video,ox,oy,side,side,0,0,N,N);
 const px=tctx.getImageData(0,0,N,N).data,rgb=new Uint8Array(N*N*3);
 for(let i=0,j=0;i<px.length;i+=4,j+=3){rgb[j]=px[i];rgb[j+1]=px[i+1];rgb[j+2]=px[i+2]}
 const head={size:N,crop:[ox,oy,s],box:[(x0-ox)*s,(y0-oy)*s,(x1-ox)*s,(y1-oy)*s],t:now,mirror,sensitivity:+$('tsens').value};
 tcam.busy=true;tcam.last=now;
 fetch('./tongue',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Face-Crop':JSON.stringify(head)},body:rgb})
  .then(r=>r.json().then(j=>{tcam.sent++;
   if(r.ok&&!j.error){tcam.target=j.weights||{};tcam.level=j.level;tcam.at=performance.now();tcam.info=j}
   else{tcam.failed++;tcam.error=j.error||j.reason||String(r.status);if(!r.ok){tcam.state=j.state||'failed';tcam.reason=j.reason||'';tcam.target={};showTongue()}}}))
  .catch(e=>{tcam.failed++;tcam.error=String(e)}).finally(()=>{tcam.busy=false});
}
function easeTongue(){
 if(performance.now()-tcam.at>1500)tcam.target={};      // no answer for 1.5 s (face lost, worker stopped)
 let moved=false;
 for(const n of new Set([...Object.keys(tcam.target),...Object.keys(tcam.w)])){
  const t=tcam.target[n]||0,w=tcam.w[n]||0;if(Math.abs(t-w)<.002){if(!t)delete tcam.w[n];else tcam.w[n]=t;continue}
  tcam.w[n]=w+(t-w)*.3;moved=true;
 }
 return moved;
}

renderer.setAnimationLoop(()=>{
 sendRelay();
 const held=tongueKey||tonguePress,t=held?1:0;
 if(tongueButton&&tongueButton.classList.contains('on')!==held)tongueButton.classList.toggle('on',held);
 const eased=easeTongue();
 if(Math.abs(tongue-t)>.005){tongue+=(t-tongue)*.25;apply()}else if(eased)apply();
 controls.update();renderer.render(scene,camera)});

if(q.has('pose')){
 // Review mode: fixed weights, fixed head, no webcam.
 for(const kv of q.get('pose').split(',').filter(Boolean)){const [n,w]=kv.split(':');weights[n]=+w}
 if(q.has('smirk'))$('smirk').value=q.get('smirk');
 apply();bars();setHead(...['yaw','pitch','roll'].map(k=>THREE.MathUtils.degToRad(+(q.get(k)||0))));
 $('cam').style.display='none';status('Review pose','ok');window.__face.ready=true;
}else{
 status('Starting the face tracker…');pollTongue();
 const {FaceLandmarker,FilesetResolver}=await import('./vendor/mediapipe/vision_bundle.mjs');
 const fileset=await FilesetResolver.forVisionTasks('./vendor/mediapipe/wasm');
 let tracker;
 for(const delegate of ['GPU','CPU']){
  try{tracker=await FaceLandmarker.createFromOptions(fileset,{baseOptions:{modelAssetPath:'./model/face_landmarker.task',delegate},runningMode:'VIDEO',numFaces:1,
   outputFaceBlendshapes:true,outputFacialTransformationMatrixes:true});window.__face.delegate=delegate;break}catch(e){console.warn(delegate,e)}
 }
 status('Asking for the webcam…');
 const video=$('cam');
 try{video.srcObject=await navigator.mediaDevices.getUserMedia({video:{width:640,height:480,facingMode:'user'},audio:false});await video.play()}
 catch(e){status('Webcam unavailable: '+e.message,'bad');throw e}
 status('Tracking. Make a face!','ok');window.__face.ready=true;
 let last=-1,raw={};
 $('calib').onclick=()=>{calib={...raw};$('calib').classList.add('on');status('Calibrated to your relaxed face','ok')};
 const M=new THREE.Matrix4(),R=new THREE.Euler();
 const pose={yaw:0,pitch:0,roll:0};
 function track(){
  if(video.readyState>=2&&video.currentTime!==last){
   last=video.currentTime;const r=tracker.detectForVideo(video,performance.now());
   window.__face.frames++;window.__face.face=!!(r.faceBlendshapes&&r.faceBlendshapes.length);
   if(window.__face.face){
    if($('status').textContent.startsWith('Looking'))status('Tracking. Make a face!','ok');
    raw={};for(const c of r.faceBlendshapes[0].categories)raw[c.categoryName]=c.score;
    const gain=+$('gain').value,a=+$('smooth').value;target={};
    for(const [k,s] of Object.entries(raw)){
     const outs=MAP[k];if(!outs)continue;
     let w=calib?Math.max(0,(s-(calib[k]||0))/Math.max(1-(calib[k]||0),.2)):s;
     for(let n of outs){
      if(mirror!==swap)n=flip(n);
      const g=GAZE.test(n)?1:gain;target[n]=Math.max(target[n]||0,Math.min(w*g,GAZE.test(n)||LIPS.test(n)?1:1.25));
     }
    }
    for(const n of new Set([...Object.keys(target),...Object.keys(weights)]))weights[n]=(weights[n]||0)*a+(target[n]||0)*(1-a);
    apply();
    if(r.facialTransformationMatrixes&&r.facialTransformationMatrixes.length){
     M.fromArray(r.facialTransformationMatrixes[0].data);R.setFromRotationMatrix(M,'YXZ');
     let yaw=R.y,pitch=R.x,roll=R.z;if(mirror){yaw=-yaw;roll=-roll}
     pose.yaw=pose.yaw*a+yaw*(1-a);pose.pitch=pose.pitch*a+pitch*(1-a);pose.roll=pose.roll*a+roll*(1-a);
     setHead(pose.yaw,pose.pitch,pose.roll);
    }
    sendTongue(video,r.faceLandmarks[0]);
    if(window.__face.frames%6===0){bars();if(tcam.state==='ready')showTongue()}
   }else if(window.__face.frames%30===0)status('Looking for your face…');
  }
  requestAnimationFrame(track);
 }
 track();
}
