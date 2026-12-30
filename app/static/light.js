/* The room's light: slow bright ribbons behind everything, bent by the one pane marked data-lens. */
const calm = matchMedia("(prefers-reduced-motion:reduce)");
const VERT = "attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}";
const FRAG = `
precision highp float;
uniform vec2 size; uniform float t, level, bend; uniform vec3 tint; uniform vec2 at; uniform vec4 lens; uniform float round;
vec2 flow(vec2 p){
  for(int i=0;i<4;i++){ float k=float(i); p+=.42*vec2(sin(p.y*1.55+t*(.21+k*.05)+k*1.7),cos(p.x*1.35-t*(.17+k*.04)+k*2.3)); }
  return p;
}
float light(vec2 px){
  vec2 p=(px-.5*size)/min(size.x,size.y)*2.4;
  vec2 q=flow(p+(at-.5)*.35);
  float broad=.5+.5*sin(q.x*1.1+q.y*.8);
  float thread=pow(1.-abs(sin(q.x*1.9-q.y*1.3)),9.);
  float fine=pow(1.-abs(sin(q.x*3.1+q.y*2.3+1.)),14.);
  float fall=smoothstep(2.6,-.6,length(p-vec2(-1.3,.9)));
  return (broad*broad*.5+thread*.62*broad+fine*.3*broad)*(.42+fall);
}
float pane(vec2 p){ vec2 h=lens.zw*.5; vec2 q=abs(p-lens.xy-h)-h+round; return length(max(q,0.))+min(max(q.x,q.y),0.)-round; }
vec3 shine(vec3 base,vec3 s){
  vec3 lit=clamp(s*level*1.35,0.,1.);
  vec3 shade=pow(tint,vec3(1.75))*.34;                 // first a deep shade of the colour, then the colour, then white
  vec3 c=mix(base,shade,smoothstep(0.,.3,lit));
  c=mix(c,tint*.95,smoothstep(.12,1.,lit));
  return c+mix(tint,vec3(1.),.6)*pow(lit,vec3(2.4))*.45;
}
void main(){
  vec2 px=gl_FragCoord.xy; px.y=size.y-px.y;
  vec2 f=vec2(px.x,size.y-px.y);
  vec3 deep=vec3(.010,.135,.135), kelp=vec3(.025,.285,.262);
  float d=lens.z>1.?pane(px):1e3;
  vec3 c;
  if(d<0.){
    // each side bends on its own, so the corners blend with no seam
    float rim=min(lens.w*.34,min(size.x,size.y)*.15); vec2 h=lens.zw*.5, r=px-lens.xy-h, k=clamp(1.-(h-abs(r))/rim,0.,1.);
    vec2 push=pow(k,vec2(2.4))*sign(r)*rim*bend; push.y=-push.y;
    float e=1.-clamp(length(k),0.,1.);
    vec2 mid=vec2(lens.x+h.x,size.y-lens.y-h.y), g=mix(f,mid,.12);
    vec3 s=vec3(light(g-push*1.6),light(g-push*1.95),light(g-push*2.35));
    c=shine(mix(deep,kelp,s),s*(.55+.9*(1.-e)));
    c+=mix(tint,vec3(1.),.4)*pow(1.-e,8.)*.22*level*(.55-.45*sign(r.y)*k.y);
  } else {
    float s=light(f);
    c=shine(mix(deep,kelp,vec3(s)),vec3(s)*.8);
    c*=1.-.35*smoothstep(26.,0.,d)*step(d,999.);
  }
  c+=(fract(sin(dot(px,vec2(12.9898,78.233)))*43758.5453)-.5)/90.;
  gl_FragColor=vec4(c,1.);
}`;

const hex = (s) => [1, 3, 5].map((i) => parseInt(s.slice(i, i + 2), 16) / 255);
let want = hex("#ffb648"), now = [...want], wantLevel = 1, level = 0, bend = 0, wake = () => {};

/** Colour the light, and dim it where the work needs quiet. */
export function setLight(colour, strength = 1) {
  want = hex(colour); wantLevel = strength;
  document.documentElement.style.setProperty("--glow", colour);
  wake();
}

function start(canvas) {
  const gl = canvas.getContext("webgl", { antialias: false, alpha: false, powerPreference: "low-power" });
  if (!gl) return canvas.remove();  // the page's own gradient shows instead
  const program = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { console.warn(gl.getShaderInfoLog(s)); return canvas.remove(); }
    gl.attachShader(program, s);
  }
  gl.linkProgram(program); gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const spot = gl.getAttribLocation(program, "a"); gl.enableVertexAttribArray(spot); gl.vertexAttribPointer(spot, 2, gl.FLOAT, false, 0, 0);
  const u = Object.fromEntries(["size", "t", "level", "bend", "tint", "at", "lens", "round"].map((n) => [n, gl.getUniformLocation(program, n)]));

  let scale = 0.7, last = 0, clock = 8, busyUntil = 0, frame = 0, slow = 0;
  const at = [0.5, 0.5], aim = [0.5, 0.5];
  const resize = () => { canvas.width = Math.max(1, Math.round(innerWidth * scale)); canvas.height = Math.max(1, Math.round(innerHeight * scale)); gl.viewport(0, 0, canvas.width, canvas.height); wake(); };
  const ease = (a, b, dt, rate) => a + (b - a) * (1 - Math.exp(-dt * rate));

  function draw(ms) {
    frame = 0;
    if (document.hidden) return;
    const still = calm.matches, lively = ms < busyUntil;
    // Full speed while something is changing, half speed at rest: enough for slow light, and kind to laptops
    if (!still && !lively && ms - last < 30) { frame = requestAnimationFrame(draw); return; }
    const gap = ms - last, dt = still ? 9 : Math.min(0.1, gap / 1000);
    last = ms;
    if (lively && gap > 34 && gap < 250 && ++slow > 40 && scale > 0.35) { scale *= 0.7; slow = 0; resize(); }
    if (!still) clock += dt * 0.55;
    now = now.map((v, i) => ease(v, want[i], dt, 3.2)); level = ease(level, wantLevel, dt, 2.2);
    at[0] = ease(at[0], aim[0], dt, 1.8); at[1] = ease(at[1], aim[1], dt, 1.8);
    const el = document.querySelector("[data-lens]"), r = el?.getBoundingClientRect();
    bend = ease(bend, !r ? 0 : el.closest(".over") ? 1.9 : 1, dt, r ? 4 : 30);
    gl.uniform2f(u.size, canvas.width, canvas.height); gl.uniform1f(u.t, clock); gl.uniform1f(u.level, level); gl.uniform1f(u.bend, bend);
    gl.uniform3fv(u.tint, now); gl.uniform2fv(u.at, at);
    gl.uniform4f(u.lens, ...(r ? [r.left, r.top, r.width, r.height].map((v) => v * scale) : [0, 0, 0, 0]));
    gl.uniform1f(u.round, r ? parseFloat(getComputedStyle(el).borderTopLeftRadius) * scale : 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (!still) frame = requestAnimationFrame(draw);
  }
  wake = () => { busyUntil = performance.now() + 1400; if (!frame) frame = requestAnimationFrame(draw); };
  addEventListener("resize", resize);
  addEventListener("scroll", () => calm.matches && wake(), { passive: true, capture: true });
  addEventListener("pointermove", (e) => { aim[0] = e.clientX / innerWidth; aim[1] = 1 - e.clientY / innerHeight; }, { passive: true });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { last = performance.now(); wake(); } });
  canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); canvas.hidden = true; });
  // With motion turned off nothing repeats, so redraw when the page's own shape changes
  new MutationObserver(() => calm.matches && wake()).observe(document.body, { childList: true, subtree: true });
  resize();
}
const canvas = document.getElementById("light");
if (canvas) start(canvas);
