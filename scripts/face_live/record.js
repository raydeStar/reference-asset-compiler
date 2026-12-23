// One press records a take: the picture side by side with the character, the plain camera clip, and the motion.
// All three go to the page's own server, which writes them to a folder on this computer. Nothing else gets them.
const TYPES=['video/mp4;codecs=avc1.640028','video/mp4;codecs=avc1.42E01E','video/webm;codecs=vp9','video/webm;codecs=vp8','video/webm'];
const W=1920,H=720,LIMIT=60;                                    // two 4:3 halves: a narrower cut loses a waving hand
const stamp=()=>{const d=new Date(),p=n=>String(n).padStart(2,'0');return`${d.getFullYear()}${p(d.getMonth()+1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`};
export class Recorder{
 // stage: the character's canvas. read(): {bones:{node:[x,y,z,w]}, moves:{node:[x,y,z]}, shapes:{name:w}} right now.
 constructor({stage,video,mirror,read,say}){Object.assign(this,{stage,video,mirror,read,say});this.state='idle';this.sheet=document.createElement('canvas');this.sheet.width=W;this.sheet.height=H;this.ctx=this.sheet.getContext('2d')}
 async toggle(wait=3){
  if(this.state==='recording')return this.stop();if(this.state!=='idle')return;
  this.state='counting';for(let n=wait;n>0;n--){this.say(String(n));await new Promise(r=>setTimeout(r,1000));if(this.state!=='counting')return}
  this.begin();
 }
 begin(){
  this.type=TYPES.find(t=>MediaRecorder.isTypeSupported(t));this.take=stamp();this.frames=[];this.start=performance.now();this.last=-1;
  const camera=this.video.srcObject||this.video.captureStream?.();
  const one=(stream,rate)=>{const parts=[],r=new MediaRecorder(stream,{mimeType:this.type,videoBitsPerSecond:rate});r.ondataavailable=e=>e.data.size&&parts.push(e.data);const done=new Promise(ok=>{r.onstop=()=>ok(new Blob(parts,{type:this.type.split(';')[0]}))});r.start(1000);return{r,done}};
  this.compose();this.jobs={'side-by-side':one(this.sheet.captureStream(30),16e6)};
  if(camera?.getVideoTracks().length)this.jobs.webcam=one(new MediaStream(camera.getVideoTracks()),10e6);
  this.state='recording';this.say('rec');
 }
 _half(image,w,h,x,flip){                                         // fill half the sheet, cut from the middle
  if(!w||!h)return;const k=Math.max(W/2/w,H/h),sw=W/2/k,sh=H/k,c=this.ctx;c.save();if(flip){c.translate(x*2+W/2,0);c.scale(-1,1)}
  c.drawImage(image,(w-sw)/2,(h-sh)/2,sw,sh,x,0,W/2,H);c.restore();
 }
 compose(){this._half(this.video,this.video.videoWidth,this.video.videoHeight,0,this.mirror());this._half(this.stage,this.stage.width,this.stage.height,W/2,false);this.ctx.fillStyle='#0d1118';this.ctx.fillRect(W/2-2,0,4,H)}
 // Call right after the character is drawn.
 frame(){
  if(this.state!=='recording')return;const t=(performance.now()-this.start)/1000;if(t-this.last<1/32)return;this.last=t;
  this.compose();this.frames.push({t:+t.toFixed(4),...this.read()});this.say('rec',t);if(t>LIMIT)this.stop();
 }
 async stop(){
  this.state='saving';this.say('Saving…');const ext=this.type.startsWith('video/mp4')?'mp4':'webm',files=[];
  for(const {r} of Object.values(this.jobs))r.stop();
  for(const [name,{done}] of Object.entries(this.jobs))files.push([`${name}.${ext}`,await done]);
  files.push(['motion.json',new Blob([JSON.stringify({format:'rac-take',version:1,frames:this.frames})],{type:'application/json'})]);
  let folder='';
  try{for(const [part,blob] of files){const a=await fetch('./take',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Take':`${this.take}/${part}`},body:blob});if(!a.ok)throw new Error(`${part}: ${a.status}`);folder=(await a.json()).folder}
   this.say('Saved to '+folder,0,true)}
  catch(e){this.say('Could not save the take: '+e.message)}
  this.state='idle';this.saved=folder;return folder;
 }
}
