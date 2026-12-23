// rac body-live: turns MediaPipe body, hand and head readings into rotations for any humanoid skeleton.
// Everything is worked out from the character's own rest pose, so no rig needs hand settings: a bone's turn is
// "how far its direction has to swing from rest to match yours". World axes are glTF's: x to the character's
// left, y up, z toward the viewer; the character faces +z.
import * as THREE from 'three';

const V=(x=0,y=0,z=0)=>new THREE.Vector3(x,y,z),Q=()=>new THREE.Quaternion();
export const UP=V(0,1,0);
export const smoothstep=(a,b,x)=>{const t=Math.min(Math.max((x-a)/(b-a),0),1);return t*t*(3-2*t)};
const sub=(a,b)=>a.clone().sub(b),unit=v=>v.clone().normalize();
const mid=(a,b)=>a.clone().add(b).multiplyScalar(.5);

// A turn whose first axis is a and whose second lies toward b.
export function frame(a,b){
 const x=unit(a),z=V().crossVectors(x,b).normalize(),y=V().crossVectors(z,x);
 return Q().setFromRotationMatrix(new THREE.Matrix4().makeBasis(x,y,z));
}
// The turn that takes the pair (a0,b0) to (a,b).
export const turn=(a0,b0,a,b)=>frame(a,b).multiply(frame(a0,b0).invert());
const arc=(a,b)=>Q().setFromUnitVectors(unit(a),unit(b));
// How far q turns about the axis v, in radians.
function twist(q,v){const u=unit(v);return 2*Math.atan2(q.x*u.x+q.y*u.y+q.z*u.z,q.w)}
const wrap=t=>{t=(t+Math.PI)%(2*Math.PI);return(t<0?t+2*Math.PI:t)-Math.PI};

// One Euro filter (Casiez 2012): steady when you are still, quick when you move.
export class Steady{
 constructor(cutoff=1.5,speed=4){this.cutoff=cutoff;this.speed=speed;this.x=null;this.v=null;this.t=0}
 reset(){this.x=null}
 next(p,t){
  if(!this.x||t-this.t>.5){this.x=p.clone();this.v=V();this.t=t;return this.x.clone()}
  const dt=Math.max(t-this.t,1e-3);this.t=t;
  const a=f=>{const r=2*Math.PI*f*dt;return r/(r+1)};
  const v=sub(p,this.x).divideScalar(dt);this.v.lerp(v,a(3));
  this.x.lerp(p,a(this.cutoff+this.speed*this.v.length()));return this.x.clone();
 }
}

// MediaPipe's body points. The character's own side s reads yours, or your other side when he mirrors you.
const POINTS={shoulder:[11,12],elbow:[13,14],wrist:[15,16],pinky:[17,18],index:[19,20],hip:[23,24],knee:[25,26],
 ankle:[27,28],heel:[29,30],toe:[31,32],ear:[7,8]};
export const pointOf=(name,side,mirror)=>POINTS[name][(side==='l')!==mirror?0:1];
export const place=(p,mirror)=>V(mirror?-p.x:p.x,-p.y,-p.z);

const FINGERS={thumb:[1,2,3,4],index:[5,6,7,8],middle:[9,10,11,12],ring:[13,14,15,16],pinky:[17,18,19,20]};

export class Body{
 // bones: canonical name -> THREE.Object3D (see body_live.py), every one below `root`, in its rest pose.
 constructor(bones,root){
  root.updateMatrixWorld(true);this.bones=bones;this.H={};this.R={};this.L={};
  const index=new Map(Object.entries(bones).map(([n,o])=>[o,n]));
  // Bones no name matched still sit between the ones that did, so follow the real tree.
  this.order=[];this.parent={};this.object={};
  const visit=(o,above)=>{let name=above;
   if(o.isBone||index.has(o)){name=index.get(o)||'#'+o.uuid;this.object[name]=o;this.parent[name]=above;this.order.push(name);
    this.H[name]=o.getWorldPosition(V());this.R[name]=o.getWorldQuaternion(Q())}
   for(const c of o.children)visit(c,name)};
  visit(root,null);
  this.base=bones.pelvis.parent.getWorldQuaternion(Q());this.baseMatrix=bones.pelvis.parent.matrixWorld.clone().invert();
  const H=this.H;this.spine=[];
  for(let n=this.parent.neck||this.parent.head;n&&n!=='pelvis';n=this.parent[n])this.spine.unshift(n);
  this.necks=[];for(let n=this.parent.head;n&&!this.spine.includes(n)&&n!=='pelvis';n=this.parent[n])this.necks.unshift(n);
  this.height=H.head.y+.12;this.unit=this.height/1.72;
  this.torso0=sub(mid(H.upperarm_l,H.upperarm_r),mid(H.thigh_l,H.thigh_r));
  this.hips0=sub(H.thigh_l,H.thigh_r);this.shoulders0=sub(H.upperarm_l,H.upperarm_r);
  this.limb={};
  for(const s of 'lr'){
   this.limb['arm_'+s]=this._limb(`upperarm_${s}`,`lowerarm_${s}`,`hand_${s}`,V(0,0,1));
   this.limb['leg_'+s]=this._limb(`thigh_${s}`,`calf_${s}`,`foot_${s}`,V(0,0,-1));
   const f=H[`foot_${s}`],b=H[`ball_${s}`]||f.clone().add(V(0,0,.13*this.unit)),d=unit(sub(b,f).setY(0)),u=this.unit;
   this.limb['leg_'+s].sole=[f.clone().addScaledVector(d,-.05*u),b.clone(),b.clone().addScaledVector(d,.09*u)].map(p=>sub(p.setY(0),f));
   this.limb['leg_'+s].ahead=d;
  }
  this.spun={};this.lock={l:null,r:null};this.held={l:{f:null,age:9},r:{f:null,age:9}};this.D={};this.pelvis=H.pelvis.clone();this.out={};
  for(const n of this.order)this.D[n]=Q();
 }
 _limb(a,b,c,bend){
  const u=sub(this.H[b],this.H[a]),f=sub(this.H[c],this.H[b]),guess=V().crossVectors(u,bend).normalize(),n=V().crossVectors(unit(u),unit(f));
  // A rig whose rest joint is really bent says which way it bends; a straight one bends as people do.
  return{a,b,c,u,f,n:n.length()>.08&&n.dot(guess)>0?n.normalize():guess,l1:u.length(),l2:f.length()};
 }
 // Swing both bones of an arm or leg onto directions u and f. `carry` is the turn of what it hangs from.
 _swing(limb,u,f,carry,D){
  const flex=V().crossVectors(unit(u),unit(f)),bent=smoothstep(.15,.45,flex.length());
  const carried=limb.n.clone().applyQuaternion(carry).applyQuaternion(arc(limb.u.clone().applyQuaternion(carry),u));
  const n=flex.length()>1e-4?carried.multiplyScalar(1-bent).addScaledVector(flex.normalize(),bent):carried;
  D[limb.a]=turn(limb.u,limb.n,u,n);D[limb.b]=turn(limb.f,limb.n,f,n);
 }
 // Where a bone's joint is, given turns D and the pelvis at p.
 at(name,D=this.D,p=this.pelvis){
  const chain=[];for(let n=name;n&&n!=='pelvis';n=this.parent[n])chain.unshift(n);
  const out=p.clone();for(const n of chain){const q=this.parent[n];out.add(sub(this.H[n],this.H[q]).applyQuaternion(D[q]||Q()))}
  return out;
 }
 _fill(D){for(const n of this.order)if(!D[n]&&this.parent[n]&&D[this.parent[n]])D[n]=D[this.parent[n]].clone();else if(!D[n])D[n]=Q()}

 // reading: {points:{name_s:{p,c}}, shift, rise, head:{q,c}, hands:{l:{p:[21],c},r}, legs, hips} (c = 0..1 trust)
 solve(reading,dt){
  const H=this.H,D={},P=reading.points,seen=reading.body,ease=x=>x.clone();
  const get=(n,s)=>P[`${n}_${s}`];
  let chest=Q(),pelvis=Q();
  if(seen){
   const sl=get('shoulder','l').p,sr=get('shoulder','r').p,hl=get('hip','l').p,hr=get('hip','r').p,hc=reading.hips;
   const up=unit(sub(mid(sl,sr),mid(hl,hr))),lean=UP.clone().lerp(up,hc).normalize();
   chest=turn(this.shoulders0,this.torso0,sub(sl,sr),lean);
   const real=turn(this.hips0,this.torso0,sub(hl,hr),UP.clone().lerp(lean,.55).normalize());
   // With the hips out of sight, the back takes some of the shoulders' turn, 20 degrees at most; the hips take the rest.
   const y=new THREE.Euler().setFromQuaternion(chest,'YXZ').y;pelvis.setFromEuler(new THREE.Euler(0,y-THREE.MathUtils.clamp(y*.45,-.35,.35),0));
   pelvis.slerp(real,hc);
  }
  D.pelvis=pelvis;
  this.spine.forEach((n,i)=>{D[n]=pelvis.clone().slerp(chest,(i+1)/this.spine.length)});
  // Head: your own turn from the face tracker, shared out along the neck.
  const head=reading.head?Q().slerp(reading.head.q,1):chest.clone();
  const nod=chest.angleTo(head),cap=1.25;if(nod>cap)head.copy(chest.clone().slerp(head,cap/nod));
  const look=chest.clone().slerp(head,reading.head?reading.head.c:0);
  this.necks.forEach((n,i)=>{D[n]=chest.clone().slerp(look,(i+1)/(this.necks.length+1)*.8)});D.head=look;
  for(const s of 'lr'){
   const out=s==='l'?1:-1,arm=this.limb['arm_'+s],c=seen?Math.min(get('shoulder',s).c,get('elbow',s).c):0,cw=seen?Math.min(c,get('wrist',s).c):0;
   const u0=V(out*.2,-1,.03).normalize().applyQuaternion(chest),f0=V(out*.08,-1,.2).normalize().applyQuaternion(chest);
   const u=seen?u0.clone().lerp(unit(sub(get('elbow',s).p,get('shoulder',s).p)),c).normalize():u0;
   // A hand that leaves the picture: a raised arm keeps its last bend, a lowered one relaxes within a second.
   const kept=this.held[s],read=seen?unit(sub(get('wrist',s).p,get('elbow',s).p)):f0;
   if(cw>.6){kept.f=read.clone().applyQuaternion(chest.clone().invert());kept.age=0}else kept.age+=dt;
   const loose=(c>.5?u.clone().lerp(f0,.4):f0.clone()).normalize(),raised=smoothstep(-.75,-.35,u.dot(UP.clone().applyQuaternion(chest)));
   if(kept.f)loose.lerp(kept.f.clone().applyQuaternion(chest),Math.max(raised*(1-smoothstep(2.5,4,kept.age)),1-smoothstep(.3,1,kept.age))).normalize();
   const f=seen?loose.lerp(read,cw).normalize():f0;
   // The collarbone lifts with a raised arm; without it the shoulder tears.
   const collar=`clavicle_${s}`,raise=smoothstep(0,1,u.dot(UP.clone().applyQuaternion(chest)))*.42;
   D[collar]=Q().setFromAxisAngle(V(0,0,out).applyQuaternion(chest),raise).multiply(chest);
   this._swing(arm,u,f,D[collar],D);
   this._hand(s,D,reading,cw);
   this._share(D,s);
  }
  // Legs, then the hips' height: whatever foot is lowest stands on the floor.
  const lc=reading.legs;
  for(const s of 'lr'){
   const leg=this.limb['leg_'+s],c=seen?lc*Math.min(get('knee',s).c,get('ankle',s).c):0;
   const u0=leg.u.clone().applyQuaternion(pelvis),f0=leg.f.clone().applyQuaternion(pelvis);
   const u=c>0?unit(u0).lerp(unit(sub(get('knee',s).p,get('hip',s).p)),c).normalize():u0;
   const f=c>0?unit(f0).lerp(unit(sub(get('ankle',s).p,get('knee',s).p)),c).normalize():f0;
   this._swing(leg,u,f,pelvis,D);
   let ahead=leg.ahead.clone().applyQuaternion(pelvis).setY(0).normalize();
   if(c>0){const toe=unit(sub(get('toe',s).p,get('heel',s).p)),level=toe.clone().setY(0);
    // Small tilts of a standing foot are camera noise; a real tiptoe or a lifted foot is not.
    const pitch=Math.asin(THREE.MathUtils.clamp(toe.y,-1,1)),kept=Math.sign(pitch)*Math.max(0,Math.abs(pitch)-.3)*1.2;
    if(level.length()>.3){level.normalize().multiplyScalar(Math.cos(kept)).setY(Math.sin(kept));ahead=ahead.lerp(level,c).normalize()}}
   D[leg.c]=turn(leg.ahead,UP,ahead,UP);
  }
  this._fill(D);
  const zero=V(),low={},ankle={};
  for(const s of 'lr'){const leg=this.limb['leg_'+s];ankle[s]=this.at(leg.c,D,zero);
   low[s]=Math.min(...leg.sole.map(p=>p.clone().applyQuaternion(D[leg.c]).y))+ankle[s].y}
  const rise=reading.rise*this.unit,rest0=mid(H.foot_l,H.foot_r);
  const goal=V(reading.shift*this.unit,-Math.min(low.l,low.r)+rise,rest0.z-(ankle.l.z+ankle.r.z)/2);
  const k=1-Math.exp(-dt*(rise>.01?45:30));this.pelvis.x+=(goal.x-this.pelvis.x)*k;this.pelvis.y+=(goal.y-this.pelvis.y)*k;this.pelvis.z+=(goal.z-this.pelvis.z)*k*.5;
  for(const s of 'lr')this._plant(s,D,low,rise,dt,seen&&get('ankle',s)?get('ankle',s).v||0:0);
  this._fill(D);
  // The screen draws more often than the camera sees, so every turn eases rather than steps.
  const e=1-Math.exp(-dt*45);for(const n of this.order)this.D[n].slerp(D[n],e);
  return this;
 }
 _hand(s,D,reading,cw){
  const H=this.H,h=`hand_${s}`,arm=D[`lowerarm_${s}`],hand=reading.hands[s];D[h]=arm.clone();
  const m=H[`middle_01_${s}`],i=H[`index_01_${s}`],p=H[`pinky_01_${s}`],w=H[h];
  if(m&&i&&p&&cw>0){
   let q=null,trust=0;
   if(hand&&hand.c>0){const a=hand.p;q=turn(sub(m,w),sub(p,i),sub(a[9],a[0]),sub(a[17],a[5]));trust=hand.c}
   else if(reading.points[`index_${s}`]){const P=n=>reading.points[`${n}_${s}`].p,a=sub(mid(P('index'),P('pinky')),P('wrist')),b=sub(P('pinky'),P('index'));
    if(a.length()>.02&&b.length()>.01){q=turn(sub(m,w),sub(p,i),a,b);trust=.45}}
   if(q){const bend=arm.angleTo(q),cap=1.7;if(bend>cap)q=arm.clone().slerp(q,cap/bend);D[h]=arm.clone().slerp(q,trust*cw)}
  }
  for(const [name,ids] of Object.entries(FINGERS))for(let k=1;k<4;k++){
   const b=`${name}_0${k}_${s}`;if(!H[b])continue;let above=this.parent[b];while(above&&!D[above])above=this.parent[above];
   const carry=D[above]||D[h];D[b]=carry.clone();if(!hand||!hand.c)continue;
   const next=H[`${name}_0${k+1}_${s}`],before=H[`${name}_0${k-1}_${s}`],rest=next?sub(next,H[b]):before?sub(H[b],before):null;if(!rest)continue;
   const want=sub(hand.p[ids[k]],hand.p[ids[k-1]]);if(want.length()<1e-4)continue;
   const full=arc(rest.clone().applyQuaternion(carry),want).multiply(carry),bend=carry.angleTo(full);
   D[b]=carry.clone().slerp(full,Math.min(1,1.75/Math.max(bend,1e-6))*hand.c);
  }
 }
 // A share of each limb's twist goes to its twist bones, so wrists and shoulders do not wring.
 _share(D,s){
  const run=(key,q,axis)=>{let t=twist(q,axis);const was=this.spun[key]??0;t=was+wrap(t-was);if(Math.abs(t)>3.4)t=wrap(t);return this.spun[key]=t};
  const lower=`lowerarm_${s}`,upper=`upperarm_${s}`,arm=this.limb['arm_'+s];
  const roll=run('w'+s,D[lower].clone().invert().multiply(D[`hand_${s}`]),arm.f);
  for(const [n,f] of [[`lowerarm_twist_01_${s}`,.33],[`lowerarm_twist_02_${s}`,.67]])if(this.H[n])D[n]=D[lower].clone().multiply(Q().setFromAxisAngle(unit(arm.f),roll*f));
  const collar=D[`clavicle_${s}`],back=run('u'+s,collar.clone().invert().multiply(D[upper]),arm.u);
  for(const [n,f] of [[`upperarm_twist_01_${s}`,.67],[`upperarm_twist_02_${s}`,.33]])if(this.H[n])D[n]=D[upper].clone().multiply(Q().setFromAxisAngle(unit(arm.u),-back*f));
 }
 // A foot that stands stays put. Yours moving (m/s) lets go at once, so the stance is as wide as yours.
 _plant(s,D,low,rise,dt,speed){
  const leg=this.limb['leg_'+s],hip=this.at(leg.a,D),ankle=this.at(leg.c,D),floor=ankle.y+Math.min(...leg.sole.map(p=>p.clone().applyQuaternion(D[leg.c]).y));
  const u=this.unit,down=floor<.03*u&&rise<.02&&speed<.35;let spot=this.lock[s];
  const slip=spot?Math.hypot(ankle.x-spot.x,ankle.z-spot.z):0;
  if(!down||slip>.04*u){if(spot)spot.hold=Math.max(0,spot.hold-dt*8);if(!spot||spot.hold<=0)spot=this.lock[s]=down?{x:ankle.x,z:ankle.z,hold:0}:null}
  else if(spot)spot.hold=Math.min(1,spot.hold+dt*8);else spot=this.lock[s]={x:ankle.x,z:ankle.z,hold:0};
  const goal=ankle.clone();if(spot){goal.x+=(spot.x-goal.x)*spot.hold;goal.z+=(spot.z-goal.z)*spot.hold}
  if(floor<0)goal.y-=floor;
  if(goal.distanceTo(ankle)<1e-4)return;
  const reach=sub(goal,hip),d=Math.min(reach.length(),(leg.l1+leg.l2)*.9985),dir=unit(reach);
  const knee=leg.u.clone().applyQuaternion(D[leg.a]),ahead=V(0,0,1).applyQuaternion(D.pelvis).multiplyScalar(.02*u);
  const pole=knee.addScaledVector(dir,-knee.dot(dir)).add(ahead);pole.addScaledVector(dir,-pole.dot(dir)).normalize();
  const x=(leg.l1**2-leg.l2**2+d*d)/(2*d),at=dir.clone().multiplyScalar(x).addScaledVector(pole,Math.sqrt(Math.max(leg.l1**2-x*x,0)));
  const old=leg.u.clone().applyQuaternion(D[leg.a]);D[leg.a]=arc(old,at).multiply(D[leg.a]);
  D[leg.b]=arc(leg.f.clone().applyQuaternion(D[leg.b]),dir.clone().multiplyScalar(d).sub(at)).multiply(D[leg.b]);
 }
 // Write the turns to the skeleton.
 apply(){
  for(const n of this.order){
   const p=this.parent[n],o=this.object[n];if(!p&&n!=='pelvis')continue;
   const above=p?this.D[p].clone().multiply(this.R[p]):this.base.clone();
   o.quaternion.copy(above.invert().multiply(this.D[n].clone().multiply(this.R[n])));
  }
  this.object.pelvis.position.copy(this.pelvis.clone().applyMatrix4(this.baseMatrix));
 }
}

// Coat and skirt bones: chains that hang from the pelvis, swing with gravity and are pushed out by the legs.
export class Cloth{
 constructor(body){
  this.body=body;this.chains=[];const H=body.H;
  for(const n of body.order){
   if(!/^#/.test(n)||body.parent[n]!=='pelvis')continue;const names=[n];
   for(;;){const c=body.order.filter(m=>body.parent[m]===names.at(-1));if(c.length!==1)break;names.push(c[0])}
   if(names.length<3||H[names.at(-1)].y>H[n].y-.15*body.unit)continue;      // it must be a chain, and hang
   this.chains.push({names,at:names.map(m=>H[m].clone()),old:names.map(m=>H[m].clone()),
    room:names.map(m=>this._distances(H[m],H).map(d=>Math.min(d*.96,.12*body.unit)))});
  }
 }
 _legs(where){return['l','r'].flatMap(s=>[[where(`thigh_${s}`),where(`calf_${s}`)],[where(`calf_${s}`),where(`foot_${s}`)]])}
 _distances(p,H){return this._legs(n=>H[n]).map(([a,b])=>new THREE.Line3(a,b).closestPointToPoint(p,true,V()).distanceTo(p))}
 step(dt){
  const b=this.body,D=b.D,hip=D.pelvis,legs=this._legs(n=>b.at(n)),h=Math.min(dt,1/30);if(!(h>0))return;
  for(const c of this.chains){
   const home=c.names.map(n=>sub(b.H[n],b.H.pelvis).applyQuaternion(hip).add(b.pelvis));
   if(c.at[0].distanceTo(home[0])>.6){c.at=home.map(p=>p.clone());c.old=home.map(p=>p.clone())}
   c.at[0].copy(home[0]);
   for(let i=1;i<c.at.length;i++){
    const p=c.at[i],v=sub(p,c.old[i]).multiplyScalar(.93);c.old[i].copy(p);p.add(v);p.y-=9.8*h*h;
    p.lerp(home[i],1-Math.exp(-h*(i===1?14:7)));                            // cloth keeps its cut
   }
   for(let round=0;round<4;round++)for(let i=1;i<c.at.length;i++){
    if(c.at[i].y<.03*b.unit)c.at[i].y=.03*b.unit;                             // a hem lies on the floor
    legs.forEach(([x,y],k)=>{const near=new THREE.Line3(x,y).closestPointToPoint(c.at[i],true,V()),d=sub(c.at[i],near),r=c.room[i][k];
     if(d.length()<r)c.at[i].copy(near).addScaledVector(d.length()>1e-5?d.normalize():V(0,0,1),r)});
    const far=b.H[c.names[i]].distanceTo(b.H[c.names[i-1]]);c.at[i].copy(c.at[i-1].clone().addScaledVector(unit(sub(c.at[i],c.at[i-1])),far));
   }
   let above=hip;
   for(let i=0;i<c.names.length;i++){
    if(i+1<c.names.length)above=arc(sub(b.H[c.names[i+1]],b.H[c.names[i]]).applyQuaternion(hip),sub(c.at[i+1],c.at[i])).multiply(hip);
    D[c.names[i]].copy(above);
   }
  }
 }
}
