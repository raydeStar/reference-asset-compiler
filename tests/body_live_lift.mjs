// Run by test_body_live.py: a person of known shape in front of a known camera. Prints how far the placed joints
// are from the truth, and what the expression clean-up makes of a few readings.
import {Facing,Lift,focal} from '../scripts/face_live/lift.js';
import {louder,makeSettle} from '../scripts/face_live/face.js';
const W=1280,H=720,f=focal(W,H),Z=1.1,P=[];
const set=(i,x,y,z)=>P[i]={x,y,z};for(let i=0;i<33;i++)set(i,0,-.25,-.1);
set(7,.07,-.27,0);set(8,-.07,-.27,0);set(11,.18,0,0);set(12,-.18,0,0);set(23,.1,.5,0);set(24,-.1,.5,0);
set(13,.3,.2,-.1);set(15,.2,.05,-.29);set(14,-.24,.24,-.05);set(16,-.2,.1,-.25);          // both forearms reach at the camera
for(const [i,s] of [[25,1],[26,-1]])set(i,.1*s,.9,0);for(const [i,s] of [[27,1],[28,-1]])set(i,.1*s,1.3,0);
const marks=P.map(p=>({x:(p.x/(p.z+Z)*f+W/2)/W,y:(p.y/(p.z+Z)*f+H/2)/H,visibility:1}));
// The tracker's own guess gets near or far right but only half of how much.
const world=P.map((p,i)=>i>12&&i<17?{x:p.x,y:p.y,z:p.z*.5}:{...p});
const lift=new Lift();let out;const want=[['upperarm',11,13],['upperarm',12,14],['forearm',13,15],['forearm',14,16]];
for(const [n,a,b] of want)lift.length[n]=Math.hypot(P[a].x-P[b].x,P[a].y-P[b].y,P[a].z-P[b].z);
const L={...lift.length};for(let i=0;i<30;i++){Object.assign(lift.length,L);out=lift.solve(marks,world,W,H,1/30)}
const angle=(a,b,q)=>{const d=(p)=>[p[b].x-p[a].x,p[b].y-p[a].y,p[b].z-p[a].z],u=d(P),v=d(q),n=x=>Math.hypot(...x);return Math.acos(Math.min(1,u.reduce((s,x,i)=>s+x*v[i],0)/n(u)/n(v)))*180/Math.PI};
// A chest 32 cm wide turned by `deg`, as the tracker reports it: twisted a little, and only 45% of the depth.
const seen=(deg,arms=1)=>{const a=deg*Math.PI/180,w=P.map(p=>({...p})),dx=.16*Math.cos(a)*arms,dz=-.16*Math.sin(a)*.45;
 for(const [i,s] of [[11,1],[12,-1]])w[i]={x:dx*s,y:0,z:dz*s-.0275*s};return w};
const read=(deg,arms)=>{const f=new Facing();for(let i=0;i<60;i++)f.solve(seen(0),1/30,false);const w=f.solve(seen(deg,arms),1/30,false);return Math.atan2(-(w[11].z-w[12].z),w[11].x-w[12].x)*180/Math.PI};
const settle=makeSettle(),both=(n,x)=>({[n+'_l']:x,[n+'_r']:x});let low;
for(let i=0;i<600;i++)low=settle(both('eyes_look_down',.3),1/30);
const wide=makeSettle()({...both('outer_brow_raiser',1),...both('inner_brow_raiser',1)},1/30),blink=makeSettle()({...both('outer_brow_raiser',1),...both('inner_brow_raiser',1),...both('eyes_closed',.9)},1/30);
console.log(JSON.stringify({loud:[louder('mouthFrownLeft',.04),louder('mouthFrownLeft',.35),louder('browDownRight',.9),louder('jawOpen',.5)],turns:Object.fromEntries([0,30,50,-50,75].map(a=>[a,read(a)])),raised:read(0,.88),placed:want.slice(2).map(([,a,b])=>angle(a,b,out)),guessed:want.slice(2).map(([,a,b])=>angle(a,b,world)),
 gaze:low.eyes_look_down_l,rest:makeSettle()(both('lip_corner_puller',.3),1/30).lip_corner_puller_l,smile:makeSettle()(both('lip_corner_puller',1),1/30).lip_corner_puller_l,wide:wide.upper_lid_raiser_l,blink:blink.upper_lid_raiser_l||0}));
