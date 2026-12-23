// Run by test_body_live.py: poses a plain stand-in skeleton and prints how far each limb is from what was asked.
import * as THREE from 'three';
import {Body} from '../scripts/face_live/solve.js';
const V=(x,y,z)=>new THREE.Vector3(x,y,z),bones={},root=new THREE.Group();
const add=(name,above,x,y,z)=>{const b=new THREE.Bone(),p=above?bones[above]:null;b.name=name;(p||root).add(b);root.updateMatrixWorld(true);
 b.position.copy(p?p.worldToLocal(V(x,y,z)):V(x,y,z));root.updateMatrixWorld(true);bones[name]=b};
add('pelvis',null,0,.95,0);add('neck','pelvis',0,1.45,0);add('head','neck',0,1.58,0);
for(const [s,o] of [['l',1],['r',-1]]){add('clavicle_'+s,'pelvis',.03*o,1.4,0);add('upperarm_'+s,'clavicle_'+s,.18*o,1.4,0);add('lowerarm_'+s,'upperarm_'+s,.36*o,1.2,0);
 add('hand_'+s,'lowerarm_'+s,.54*o,1.0,.02);add('thigh_'+s,'pelvis',.1*o,.92,0);add('calf_'+s,'thigh_'+s,.11*o,.5,.01);add('foot_'+s,'calf_'+s,.12*o,.09,-.02);add('ball_'+s,'foot_'+s,.13*o,.03,.1)}
const body=new Body(bones,root),out={};
const at=n=>bones[n].getWorldPosition(V());
function hold(stance,speed,frames){const points={},put=(n,s,p)=>{points[`${n}_${s}`]={p,c:1,v:n==='ankle'?speed:0}};
 for(const [s,o] of [['l',1],['r',-1]]){const shoulder=V(.17*o,.5,0),hip=V(.1*o,0,0),knee=V((.1+stance/2)*o,-.42,.02),ankle=V((.1+stance)*o,-.84,0);
  put('shoulder',s,shoulder);put('elbow',s,shoulder.clone().add(V(.25*o,.1,0)));put('wrist',s,shoulder.clone().add(V(.35*o,.33,0)));put('hip',s,hip);put('knee',s,knee);put('ankle',s,ankle);
  put('heel',s,ankle.clone().add(V(0,-.05,-.03)));put('toe',s,ankle.clone().add(V(0,-.05,.12)))}
 const reading={body:true,points,hips:1,legs:1,shift:0,rise:0,head:null,hands:{l:null,r:null}};
 for(let i=0;i<frames;i++)body.solve(reading,1/60);body.apply();root.updateMatrixWorld(true);return points}
const angle=(a,b,c,d)=>at(b).sub(at(a)).angleTo(d.clone().sub(c))*180/Math.PI;
const wide=hold(.3,0,60);
out.limbs=Object.fromEntries([['upperarm','lowerarm','shoulder','elbow'],['lowerarm','hand','elbow','wrist'],['thigh','calf','hip','knee'],['calf','foot','knee','ankle']].map(([a,b,c,d])=>[a,angle(a+'_l',b+'_l',wide[c+'_l'].p,wide[d+'_l'].p)]));
const apart=()=>at('foot_l').x-at('foot_r').x;out.wide=apart();hold(0,1,20);out.closed=apart();
out.sole=Math.min(at('ball_l').y,at('ball_r').y);console.log(JSON.stringify(out));
