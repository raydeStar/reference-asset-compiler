// From one camera's picture to joints in space. The picture says exactly along which line of sight a joint lies; how
// far along it follows from the length of the bone it hangs on. The tracker's own 3D guess (`world`) settles only
// what that leaves open: nearer or farther, and a limb that lies flat in the picture.
// Axes are MediaPipe's: x right in the picture, y down, z away from the camera, in metres. No libraries needed.
const step=(a,b,x)=>{const t=Math.min(Math.max((x-a)/(b-a),0),1);return t*t*(3-2*t)};
const dist=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y,a.z-b.z);
// Webcams see about 73 degrees across a 16:9 picture. Ten degrees either way moves an arm by a few.
export const focal=(W,H)=>.59*Math.hypot(W,H);

// Where is this set of points if it looks like `picture` and is shaped like `world`? Least squares, closed form.
export function locate(picture,world,weight,f){
 const A=[[0,0,0],[0,0,0],[0,0,0]],B=[0,0,0];let n=0;
 picture.forEach((p,i)=>{const k=weight[i],w=world[i];if(!(k>0))return;n++;
  for(const [r,y] of [[[f,0,-p.u],p.u*w.z-f*w.x],[[0,f,-p.v],p.v*w.z-f*w.y]])for(let a=0;a<3;a++){B[a]+=k*r[a]*y;for(let c=0;c<3;c++)A[a][c]+=k*r[a]*r[c]}});
 if(n<3)return null;
 const det=m=>m[0][0]*(m[1][1]*m[2][2]-m[1][2]*m[2][1])-m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])+m[0][2]*(m[1][0]*m[2][1]-m[1][1]*m[2][0]);
 const d=det(A);if(Math.abs(d)<1e-6)return null;const s=k=>det(A.map((r,i)=>r.map((x,j)=>j===k?B[i]:x)))/d;
 return{x:s(0),y:s(1),z:s(2)};
}

// How far the body is turned. Seen from the front the tracker reads everyone a little twisted (`bias`, the near side's
// extra depth in metres: the chest 10 degrees one way, the hips 15 the other), and it sees only about half of a turn:
// its shoulders shrink instead. Shoulders do not shrink, so the width that went missing is depth. The tracker still
// says which way, and must see some turn itself: raised arms narrow the shoulders too.
const ACROSS={chest:{a:11,b:12,bias:-.055,left:[11,13,15,17,19,21],right:[12,14,16,18,20,22]},hips:{a:23,b:24,bias:.05,left:[23,25,27,29,31],right:[24,26,28,30,32]}};
export class Facing{
 constructor(){this.age=0;this.wide={};this.bias={chest:ACROSS.chest.bias,hips:ACROSS.hips.bias};this.lean=0;this.straight=false}
 // `straight`: you say you are facing the camera, upright. Without that it is learned slowly whenever you seem to be.
 square(){this.straight=true}
 solve(world,dt,half){
  const w=world.map(p=>({...p})),slow=1-Math.exp(-dt/Math.min(3+this.age,20));this.age+=dt;let front=true;
  for(const [name,{a,b,bias,left,right}] of Object.entries(ACROSS)){
   const x=world[a].x-world[b].x,y=world[a].y-world[b].y,z=world[a].z-world[b].z,flat=Math.hypot(x,y),long=Math.hypot(flat,z-this.bias[name]);
   if(this.straight){this.bias[name]=Math.min(Math.max(z,bias-.08),bias+.08);this.wide[name]=flat}
   const L=this.wide[name]??=long,off=z-this.bias[name],facing=Math.abs(off)<.12*L&&flat>.95*L&&x>0;front&&=facing;
   if(facing){this.wide[name]+=(flat-L)*slow;this.bias[name]=Math.min(Math.max(this.bias[name]+off*slow,bias-.04),bias+.04)}
   else if(long>L)this.wide[name]+=(long-L)*(1-Math.exp(-dt/2));
   const missing=Math.sqrt(Math.max(L*L-flat*flat,0)),sure=step(.03,.1,1-flat/L)*step(.06,.18,Math.abs(off)/L);
   const deep=Math.sign(off)*(Math.abs(off)*(1+.6*(1-sure))*(1-sure)+Math.max(missing,Math.abs(off))*sure),add=(deep-z)/2;
   for(const i of left)w[i].z+=add;for(const i of right)w[i].z-=add;
  }
  // From the hips up, with the legs out of the picture, an upright back reads as leaning forward.
  const ahead=(world[11].z+world[12].z-world[23].z-world[24].z)/2;
  if(half&&(this.straight||front&&Math.abs(ahead)<.13))this.lean=Math.min(Math.max(this.straight?ahead:this.lean+(ahead-this.lean)*slow,-.12),.12);
  if(half)for(let i=0;i<23;i++)w[i].z-=this.lean;
  this.straight=false;return w;
 }
}

const LIMBS=[['upperarm',11,13],['upperarm',12,14],['forearm',13,15],['forearm',14,16],['thigh',23,25],['thigh',24,26],['shin',25,27],['shin',26,28]];
export class Lift{
 constructor(){this.reset()}
 reset(){this.length={};this.z=null;this.near={}}
 // Lengths settle on your own over a few seconds; the tracker's shape wobbles from picture to picture.
 _length(name,x,dt){const was=this.length[name];return this.length[name]=was===undefined?x:was+(x-was)*(1-Math.exp(-dt*.7))}
 // Along the line of sight through (u,v), the point one bone length from `from`.
 _along(key,p,from,L,guess,f){
  const a=(p.u*p.u+p.v*p.v)/(f*f)+1,b=(p.u*from.x+p.v*from.y)/f+from.z,c=from.x**2+from.y**2+from.z**2-L*L,root=b*b-a*c,mid=b/a;
  const h=root>0?Math.sqrt(root)/a:0;let side=this.near[key]??-1;const lean=guess-mid;
  if(lean*side<-.06)side=lean<0?-1:1;this.near[key]=side;
  // A limb flat to the picture: a pixel of noise would swing it, so there the guess is kept.
  const sure=step(.55,.9,h/L),flat=Math.min(Math.max(guess,mid-h),mid+h),z=flat+(mid+side*h-flat)*sure;
  const q={x:p.u/f*z,y:p.v/f*z,z},d=dist(q,from)||1;
  return{x:from.x+(q.x-from.x)*L/d,y:from.y+(q.y-from.y)*L/d,z:from.z+(q.z-from.z)*L/d};
 }
 // marks and world: MediaPipe's 33 body points.
 solve(marks,world,W,H,dt){
  const f=focal(W,H),pic=marks.map(m=>({u:m.x*W-W/2,v:m.y*H-H/2})),inside=m=>m.x>-.02&&m.x<1.02&&m.y>-.02&&m.y<1.02;
  const w=marks.map((m,i)=>[0,7,8].includes(i)?.6*m.visibility:[11,12].includes(i)?1:[23,24,25,26,27,28].includes(i)&&inside(m)?step(.4,.8,m.visibility):0);
  const at=locate(pic,world,w,f);if(!at||at.z<.15)return null;
  this.z=this.z===null?at.z:this.z+(at.z-this.z)*(1-Math.exp(-dt*6));const out=[];
  const ray=(i,z)=>out[i]={x:pic[i].u/f*z,y:pic[i].v/f*z,z};
  for(const i of [11,12,23,24])ray(i,this.z+world[i].z);
  for(const [name,a,b] of LIMBS){const L=this._length(name,dist(world[a],world[b]),dt);
   out[b]=this._along(b,pic[b],out[a],L,out[a].z+world[b].z-world[a].z,f)}
  // What hangs on a wrist, an ankle or the neck keeps the tracker's shape.
  for(const [a,ids] of [[15,[17,19,21]],[16,[18,20,22]],[27,[29,31]],[28,[30,32]]])for(const i of ids)out[i]={x:out[a].x+world[i].x-world[a].x,y:out[a].y+world[i].y-world[a].y,z:out[a].z+world[i].z-world[a].z};
  for(let i=0;i<=10;i++)ray(i,this.z+world[i].z);
  return out;
 }
}
