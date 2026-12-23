// The tongue camera. MediaPipe reports no tongue, so with --python the local server runs GNM's landmark model on a
// close-up of your face, about 10 to 20 times a second, and answers with tongue weights (face_tongue.py).
export class TongueCamera{
 constructor(changed=()=>{}){this.state='off';this.reason='';this.busy=false;this.last=0;this.sent=0;this.failed=0;this.level=0;this.target={};this.w={};this.at=-1e9;
  this.changed=changed;this.canvas=document.createElement('canvas');this.ctx=this.canvas.getContext('2d',{willReadFrequently:true});this.poll()}
 async poll(){
  try{const j=await (await fetch('./tongue')).json();this.state=j.state;this.reason=j.reason||''}catch(e){this.state='off'}
  this.changed();if(this.state==='starting')setTimeout(()=>this.poll(),1000)}
 // points: MediaPipe's face landmarks in picture pixels.
 send(video,points,mirror,sensitivity=1){
  const now=performance.now();if(this.state!=='ready'||this.busy||now-this.last<50)return;
  let x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;for(const [x,y] of points){x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y)}
  if(x1-x0<20||y1-y0<20)return;
  // A square round the face, at most 448 px (the model's own input size); outside the picture is black.
  const side=Math.max(x1-x0,y1-y0)*1.8,ox=(x0+x1-side)/2,oy=(y0+y1-side)/2,N=Math.max(32,Math.min(448,Math.round(side))),s=N/side,c=this.ctx;
  if(this.canvas.width!==N)this.canvas.width=this.canvas.height=N;
  c.fillStyle='#000';c.fillRect(0,0,N,N);c.drawImage(video,ox,oy,side,side,0,0,N,N);
  // Raw pixels: a canvas JPEG can take a second while the trackers keep the page busy.
  const px=c.getImageData(0,0,N,N).data,rgb=new Uint8Array(N*N*3);
  for(let i=0,j=0;i<px.length;i+=4,j+=3){rgb[j]=px[i];rgb[j+1]=px[i+1];rgb[j+2]=px[i+2]}
  const head={size:N,crop:[ox,oy,s],box:[(x0-ox)*s,(y0-oy)*s,(x1-ox)*s,(y1-oy)*s],t:now,mirror,sensitivity};this.busy=true;this.last=now;
  fetch('./tongue',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Face-Crop':JSON.stringify(head)},body:rgb})
   .then(r=>r.json().then(j=>{this.sent++;
    if(r.ok&&!j.error){this.target=j.weights||{};this.level=j.level;this.at=performance.now()}
    else{this.failed++;this.error=j.error||j.reason||String(r.status);if(!r.ok){this.state=j.state||'failed';this.reason=j.reason||'';this.target={};this.changed()}}}))
   .catch(e=>{this.failed++;this.error=String(e)}).finally(()=>{this.busy=false})}
 // Call once a drawn picture; returns the eased weights.
 ease(dt){
  if(performance.now()-this.at>1500)this.target={};              // no answer lately: face lost or the worker stopped
  const k=1-Math.exp(-dt*22);
  for(const n of new Set([...Object.keys(this.target),...Object.keys(this.w)])){const t=this.target[n]||0,w=(this.w[n]||0)+(t-(this.w[n]||0))*k;if(!t&&w<.002)delete this.w[n];else this.w[n]=w}
  return this.w}
}
