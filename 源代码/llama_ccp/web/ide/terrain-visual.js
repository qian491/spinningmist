/* ================================================================ 地形 3DGS · 电影级 WebGL 查看器 2.0
   读取标准 3DGS PLY 的全部高斯，按三维协方差投影成屏幕空间椭圆，
   由远到近 alpha 合成；程序化天穹、太阳/月晕、体积雾、暗角与自动巡游。
   无 WebGL 时自动回退到全量点云的 Canvas2D 预览。 */
const TerrainVisual = (() => {
  const SH_C0 = 0.28209479177387814;
  const F_GROUND = 1, F_ATMOSPHERE = 2, F_WATER = 3, F_LIGHT = 4;
  const SKY_MOODS = {
    "拂晓薄雾": { zenith: "#132338", horizon: "#b48a7d", sun: "#ffd2a0" },
    "阴云正午": { zenith: "#112233", horizon: "#526b79", sun: "#d8e0dd" },
    "暮色黄昏": { zenith: "#19192f", horizon: "#a55232", sun: "#ffb66b" },
    "深夜无月": { zenith: "#050b17", horizon: "#172b3f", sun: "#7f9cc9" },
    "雨雾清晨": { zenith: "#12212c", horizon: "#536b73", sun: "#c9d5d3" },
    "寒潮夜半": { zenith: "#071421", horizon: "#1e3a4c", sun: "#8fb8df" },
  };
  const PRESETS = {
    wide: { label: "全景", yaw: 0.62, pitch: 0.16, distance: 3.05, targetY: 0.34 },
    landmark: { label: "地标", yaw: 0.44, pitch: 0.10, distance: 1.9, targetY: 0.72 },
    low: { label: "低机位", yaw: 0.82, pitch: 0.035, distance: 2.65, targetY: 0.30 },
    top: { label: "俯瞰", yaw: 0.65, pitch: 0.82, distance: 3.35, targetY: 0.18 },
  };
  const state = { renderer: null, lastStats: { mode: "idle", count: 0, ms: 0, fps: 0 } };
  let lastFrameAt = 0;
  let frameSamples = 0;

  function hex(value) {
    const s = String(value || "#808080").replace("#", "");
    const n = parseInt(s.length === 3 ? s.split("").map(c => c + c).join("") : s, 16);
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  }
  function lin(c) { return c.map(v => Math.pow(Math.max(0, Math.min(1, v)), 2.2)); }
  function sigmoid(v) { return 1 / (1 + Math.exp(-Math.max(-30, Math.min(30, v)))); }
  function norm3(v) { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l]; }
  function dot3(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
  function cross3(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }

  function lightFor(terrain) {
    const ev = (terrain && terrain.feature_evidence) || {}, lighting = ev.lighting || {};
    const time = lighting.time_of_day || ((terrain && terrain.features) || {}).time_of_day || "阴云正午";
    const mood = SKY_MOODS[time] || SKY_MOODS["阴云正午"];
    const palette = ((terrain && terrain.palette) || ["#1b2430", "#344455", "#748894", "#efd39b"]).map(hex);
    while (palette.length < 4) palette.push(palette[palette.length - 1]);
    const mid = lin(palette[2]), accent = lin(palette[3]);
    let zenith = lin(hex(mood.zenith)), horizon = lin(hex(mood.horizon)), sun = lin(hex(mood.sun));
    horizon = horizon.map((v, i) => Math.max(0, Math.min(2, v * 0.90 + mid[i] * 0.08)));
    const deep = zenith.map(v => v * 0.20);
    let fog = horizon.map((v, i) => v * 0.70 + mid[i] * 0.17);
    let sunColor = sun.map((v, i) => v * (1 + 0.10 * (accent[i] - 0.3)));
    let exposure = 0.92;
    if (/深夜|寒潮/.test(time)) exposure = 1.08; else if (/暮色/.test(time)) exposure = 0.90;
    const fogLevel = Number((ev.fog || {}).level || ((terrain && terrain.features) || {}).fog_level || 3);
    return {
      time, fogLevel, exposure, fogStrength: Math.max(0, Math.min(0.55, (fogLevel - 0.4) / 5.6 * 0.55)),
      zenith, horizon, deep, fogColor: fog, sunColor, sunDir: norm3([0.55, 0.22, -0.80]),
    };
  }

  function buildCamera(state, terrain, width, height) {
    const target = [0, Number(state.targetY ?? 0.34), 0];
    const yaw = Number(state.yaw ?? 0.62), pitch = Math.max(-0.12, Math.min(1.42, Number(state.pitch ?? 0.16)));
    const distance = Math.max(0.8, Math.min(9, Number(state.distance ?? 3.05)));
    const eye = [target[0] + distance * Math.sin(yaw) * Math.cos(pitch), target[1] + distance * Math.sin(pitch), target[2] + distance * Math.cos(yaw) * Math.cos(pitch)];
    const forward = norm3([target[0] - eye[0], target[1] - eye[1], target[2] - eye[2]]);
    const right = norm3(cross3(forward, [0, 1, 0]));
    const up = cross3(right, forward);
    const focal = 0.5 * height / Math.tan((41 * Math.PI / 180) / 2);
    const view = new Float32Array([
      right[0], up[0], forward[0], 0,
      right[1], up[1], forward[1], 0,
      right[2], up[2], forward[2], 0,
      -dot3(right, eye), -dot3(up, eye), -dot3(forward, eye), 1,
    ]);
    return { eye, target, forward, right, up, focal, view, fov: 41 };
  }

  /* ------------------------------------------------------------ PLY parsing (full 3DGS data) */
  function parsePly(buffer, terrain) {
    const bytes = new Uint8Array(buffer);
    let marker = -1;
    for (let i = 0; i + 11 < bytes.length; i++) {
      if (bytes[i] === 101 && bytes[i + 1] === 110 && bytes[i + 2] === 100 && bytes[i + 3] === 95 && bytes[i + 4] === 104 && bytes[i + 5] === 101 && bytes[i + 6] === 97 && bytes[i + 7] === 100 && bytes[i + 8] === 101 && bytes[i + 9] === 114 && bytes[i + 10] === 10) { marker = i + 11; break; }
    }
    if (marker < 0) throw new Error("PLY header end not found");
    let header = "";
    for (let i = 0; i < marker; i++) header += String.fromCharCode(bytes[i]);
    const match = header.match(/element\s+vertex\s+(\d+)/);
    if (!match) throw new Error("PLY vertex count missing");
    const count = Number(match[1]);
    const data = new DataView(buffer, marker, count * 17 * 4);
    const centers = new Float32Array(count * 3), colors = new Float32Array(count * 3), faces = new Float32Array(count);
    const covs = new Float32Array(count * 6), normals = new Float32Array(count * 3), flags = new Uint8Array(count);
    const structures = (terrain && terrain.structures) || [];
    let cursor = 0;
    for (const structure of structures) {
      const n = Math.max(0, Number(structure.gaussians) || 0);
      const role = String(structure.role || ""), kind = String(structure.kind || "");
      let code = 0;
      if (role === "ground") code = F_GROUND;
      else if (role === "atmosphere" || kind === "dense_fog") code = F_ATMOSPHERE;
      else if (kind === "water" || kind === "puddle") code = F_WATER;
      else if (kind === "glow" || kind === "lamp") code = F_LIGHT;
      for (let k = 0; k < n && cursor + k < count; k++) flags[cursor + k] = code;
      cursor += n;
    }
    const legacy = Number(terrain && terrain.render_version || 1) < 2;
    const pal = ((terrain && terrain.palette) || ["#1b2430", "#344455", "#748894", "#efd39b"]).map(hex);
    const lightingTint = ((terrain && terrain.feature_evidence || {}).lighting || {}).tint || [1, 1, 1];
    let gMin = 1e9, gMax = -1e9;
    if (legacy) {
      for (let i = 0; i < count; i++) if (flags[i] === F_GROUND) { const y = data.getFloat32(i * 68 + 4, true); gMin = Math.min(gMin, y); gMax = Math.max(gMax, y); }
    }
    for (let i = 0; i < count; i++) {
      const o = i * 68, base = i * 3;
      const x = data.getFloat32(o, true), y = data.getFloat32(o + 4, true), z = data.getFloat32(o + 8, true);
      const nx = data.getFloat32(o + 12, true), ny = data.getFloat32(o + 16, true), nz = data.getFloat32(o + 20, true);
      let r = Math.max(0, Math.min(1, data.getFloat32(o + 24, true) * SH_C0 + 0.5));
      let g = Math.max(0, Math.min(1, data.getFloat32(o + 28, true) * SH_C0 + 0.5));
      let b = Math.max(0, Math.min(1, data.getFloat32(o + 32, true) * SH_C0 + 0.5));
      let op = sigmoid(data.getFloat32(o + 36, true));
      let sx = Math.exp(Math.max(-12, Math.min(1.8, data.getFloat32(o + 40, true))));
      let sy = Math.exp(Math.max(-12, Math.min(1.8, data.getFloat32(o + 44, true))));
      let sz = Math.exp(Math.max(-12, Math.min(1.8, data.getFloat32(o + 48, true))));
      let qw = data.getFloat32(o + 52, true), qx = data.getFloat32(o + 56, true), qy = data.getFloat32(o + 60, true), qz = data.getFloat32(o + 64, true);
      const ql = Math.hypot(qw, qx, qy, qz) || 1; qw /= ql; qx /= ql; qy /= ql; qz /= ql;
      if (legacy) {
        if (flags[i] === F_GROUND) {
          sx *= 0.64; sy *= 0.24; sz *= 0.64; op = Math.max(0, Math.min(0.55, op * 0.36));
          const t = Math.max(0, Math.min(1, (y - gMin) / Math.max(0.001, gMax - gMin)));
          const wav = 0.5 + 0.5 * Math.sin(x * 8 + z * 5.6) * Math.cos(z * 7.2 - x * 2.7);
          const tt = Math.max(0, Math.min(1, 0.18 + 0.38 * t + 0.26 * wav + 0.13 * (0.5 + 0.5 * Math.sin((x - z) * 8.2))));
          const low = lin(pal[0]).map(v => v * 0.72), midc = lin(pal[1]).map(v => v * 0.92), highc = lin(pal[2]).map(v => v * 0.82);
          const linCol = tt < 0.5 ? low.map((v, j) => v + (midc[j] - v) * tt * 2) : midc.map((v, j) => v + (highc[j] - v) * (tt - 0.5) * 2);
          const tinted = linCol.map((v, j) => Math.pow(Math.max(0, Math.min(1, v * (0.80 + 0.20 * lightingTint[j]))), 1 / 2.2));
          r = tinted[0]; g = tinted[1]; b = tinted[2];
        } else if (flags[i] !== F_ATMOSPHERE) { sx *= 0.58; sy *= 0.58; sz *= 0.58; op = Math.min(0.97, op * 0.97); }
      }
      centers[base] = x; centers[base + 1] = y; centers[base + 2] = z;
      colors[base] = r; colors[base + 1] = g; colors[base + 2] = b; faces[i] = op;
      normals[base] = nx; normals[base + 1] = ny; normals[base + 2] = nz;
      // World covariance = R * diag(sx²,sy²,sz²) * Rᵀ (upper triangle).
      const m00 = 1 - 2 * (qy * qy + qz * qz), m01 = 2 * (qx * qy - qz * qw), m02 = 2 * (qx * qz + qy * qw);
      const m10 = 2 * (qx * qy + qz * qw), m11 = 1 - 2 * (qx * qx + qz * qz), m12 = 2 * (qy * qz - qx * qw);
      const m20 = 2 * (qx * qz - qy * qw), m21 = 2 * (qy * qz + qx * qw), m22 = 1 - 2 * (qx * qx + qy * qy);
      const a = sx * sx, bb = sy * sy, c = sz * sz;
      covs[i * 6] = m00 * m00 * a + m01 * m01 * bb + m02 * m02 * c;
      covs[i * 6 + 1] = m00 * m10 * a + m01 * m11 * bb + m02 * m12 * c;
      covs[i * 6 + 2] = m00 * m20 * a + m01 * m21 * bb + m02 * m22 * c;
      covs[i * 6 + 3] = m10 * m10 * a + m11 * m11 * bb + m12 * m12 * c;
      covs[i * 6 + 4] = m10 * m20 * a + m11 * m21 * bb + m12 * m22 * c;
      covs[i * 6 + 5] = m20 * m20 * a + m21 * m21 * bb + m22 * m22 * c;
    }
    return { count, centers, colors, opacity: faces, covs, normals, flags, id: terrain && terrain.id, source: "ply" };
  }

  function previewCloud(terrain) {
    const pts = (terrain && terrain.preview) || [];
    const count = pts.length;
    const centers = new Float32Array(count * 3), colors = new Float32Array(count * 3), opacity = new Float32Array(count);
    const covs = new Float32Array(count * 6), normals = new Float32Array(count * 3), flags = new Uint8Array(count);
    pts.forEach((p, i) => {
      centers.set([p.x || 0, p.y || 0, p.z || 0], i * 3); colors.set([p.r || 0.5, p.g || 0.5, p.b || 0.5], i * 3); opacity[i] = p.o || 0.6;
      const s2 = (p.s || 0.04) ** 2; covs[i * 6] = s2; covs[i * 6 + 3] = s2 * 0.4225; covs[i * 6 + 5] = s2 * 0.81;
      flags[i] = p.role === "ground" ? F_GROUND : p.role === "atmosphere" ? F_ATMOSPHERE : 0;
    });
    return { count, centers, colors, opacity, covs, normals, flags, id: terrain && terrain.id, source: "preview" };
  }

  /* ------------------------------------------------------------ WebGL2 renderer */
  const VS_FULL = `#version 300 es
  precision highp float;
  layout(location=0) in vec2 aPos;
  out vec2 vUv;
  void main(){ vUv=aPos*0.5+0.5; gl_Position=vec4(aPos,0.0,1.0); }`;
  const FS_SKY = `#version 300 es
  precision highp float;
  in vec2 vUv; out vec4 outColor;
  uniform vec3 uRight,uUp,uForward,uZenith,uHorizon,uDeep,uSunDir,uSunColor,uFogColor;
  uniform float uTanHalfFov,uAspect,uExposure;
  vec3 tonemap(vec3 x){ x=max(x,0.0); x=clamp((x*(2.51*x+0.03))/(x*(2.43*x+0.59)+0.14),0.0,1.0); return pow(x,vec3(1.0/2.2)); }
  void main(){
    vec2 ndc=vUv*2.0-1.0;
    vec3 dir=normalize(uForward + uRight*ndc.x*uTanHalfFov*uAspect + uUp*ndc.y*uTanHalfFov);
    float dy=dir.y;
    float t=smoothstep(-0.02,0.55,dy);
    vec3 sky=mix(uHorizon,uZenith,t);
    float below=1.0-smoothstep(-0.12,0.015,dy);
    sky=mix(sky,uDeep,below);
    float az=atan(dir.x,dir.z);
    float cloud=max(0.0,sin(az*5.0+dy*20.0)*0.5+sin(az*12.0-dy*33.0+1.3)*0.22+sin(az*23.0+dy*50.0+0.7)*0.10);
    cloud*=smoothstep(0.0,0.22,dy)*(1.0-smoothstep(0.55,0.95,dy));
    sky+=cloud*uFogColor*0.20;
    sky+=uHorizon*exp(-abs(dy)*28.0)*0.09;
    float sd=clamp(dot(dir,uSunDir),0.0,1.0);
    sky+=uSunColor*(pow(sd,8.0)*0.055+pow(sd,48.0)*0.20+pow(sd,500.0)*2.3+pow(sd,1600.0)*3.0);
    outColor=vec4(tonemap(sky*uExposure),1.0);
  }`;
  const VS_SPLAT = `#version 300 es
  precision highp float;
  layout(location=0) in vec2 aCorner;
  layout(location=1) in vec4 aCenterCovA;
  layout(location=2) in vec4 aCovB;
  layout(location=3) in vec4 aCovC;
  layout(location=4) in vec4 aColorOp;
  layout(location=5) in vec4 aNormal;
  uniform mat4 uView; uniform vec2 uRes; uniform float uFocal; uniform vec3 uSunDir;
  out vec2 vLocal; out vec4 vColor;
  void main(){
    vec3 cam=(uView*vec4(aCenterCovA.xyz,1.0)).xyz;
    vLocal=vec2(0.0); vColor=vec4(0.0); gl_Position=vec4(2.0,2.0,2.0,1.0);
    if(cam.z<=0.07) return;
    mat3 covW=mat3(aCenterCovA.w,aCovB.x,aCovB.y, aCovB.x,aCovB.z,aCovB.w, aCovB.y,aCovB.w,aCovC.x);
    mat3 Rv=mat3(uView);
    mat3 covV=Rv*covW*transpose(Rv);
    float iz=1.0/cam.z; float fx=uFocal*iz; float fy=uFocal*iz;
    vec3 j0=vec3(fx,0.0,-fx*cam.x*iz); vec3 j1=vec3(0.0,fy,-fy*cam.y*iz);
    float A=dot(j0,covV*j0)+0.30; float B=dot(j0,covV*j1); float C=dot(j1,covV*j1)+0.30;
    float mid=0.5*(A+C); float disc=sqrt(max(0.0,mid*mid-(A*C-B*B)));
    float l1=max(mid+disc,0.0001); float l2=max(mid-disc,0.0001);
    float rx=3.15*sqrt(l1); float ry=3.15*sqrt(l2);
    vec2 v1=abs(B)>1e-6 ? normalize(vec2(B,l1-A)) : (A>=C?vec2(1.0,0.0):vec2(0.0,1.0));
    vec2 s1=vec2(v1.x,-v1.y); vec2 s2=vec2(-v1.y,-v1.x);
    vec2 centerPx=vec2(0.5*uRes.x+cam.x*uFocal*iz, 0.5*uRes.y-cam.y*uFocal*iz);
    vec2 posPx=centerPx + s1*(aCorner.x*rx) + s2*(aCorner.y*ry);
    gl_Position=vec4(posPx.x/uRes.x*2.0-1.0, 1.0-posPx.y/uRes.y*2.0, 0.0, 1.0);
    vLocal=aCorner*3.15;
    vec3 col=aColorOp.rgb;
    vec3 nm=aNormal.xyz;
    float shade=0.94;
    float nl=length(nm);
    if(aNormal.w>0.5 && nl>0.1){ nm/=nl; float lam=clamp(dot(nm,uSunDir),0.0,1.0); shade=0.72+0.42*lam+0.12*max(nm.y,0.0); }
    float alpha=aColorOp.a;
    float az=aCovC.z;
    if(az<0.5){
      float rad=sqrt((aCenterCovA.x*aCenterCovA.x+aCenterCovA.z*aCenterCovA.z)/(1.16*1.16));
      float rim=1.0-smoothstep(0.66,0.99,rad);
      alpha*=0.14+0.86*rim;
    }
    vColor=vec4(clamp(col*shade,0.0,1.0),clamp(alpha,0.0,0.98));
  }`;
  const FS_SPLAT = `#version 300 es
  precision highp float;
  in vec2 vLocal; in vec4 vColor; out vec4 outColor;
  void main(){ float a=vColor.a*exp(-0.5*dot(vLocal,vLocal)); if(a<0.003) discard; outColor=vec4(vColor.rgb*a,a); }`;
  const FS_OVERLAY = `#version 300 es
  precision highp float;
  in vec2 vUv; out vec4 outColor;
  uniform float uFogStrength,uVignette,uAspect,uTime; uniform vec3 uFogColor;
  float hash(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
  float noise(vec2 p){ vec2 i=floor(p),f=fract(p); f=f*f*(3.0-2.0*f); return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y); }
  float fbm(vec2 p){ return noise(p)*0.55+noise(p*2.07+vec2(1.7,9.2))*0.28+noise(p*4.1+vec2(8.3,2.8))*0.17; }
  void main(){
    vec2 p=vUv*vec2(uAspect,1.0);
    float n=fbm(vec2(p.x*2.4+uTime*0.014,p.y*3.4));
    float band=exp(-pow((vUv.y-0.36)/0.19,2.0));
    float fogA=uFogStrength*(0.10+0.30*n)*band;
    fogA+=uFogStrength*0.10*smoothstep(0.55,0.0,vUv.y)*n;
    vec2 c=(vUv-0.5)*vec2(uAspect,1.0);
    float vig=smoothstep(0.44,0.97,length(c))*uVignette;
    float a=clamp(fogA+vig*(1.0-fogA*0.5),0.0,0.62);
    vec3 col=mix(uFogColor,vec3(0.0),clamp(vig/(fogA+vig+1e-4),0.0,1.0));
    outColor=vec4(col,a);
  }`;
  function compile(gl, type, source) {
    const sh = gl.createShader(type); gl.shaderSource(sh, source); gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error("shader compile: " + gl.getShaderInfoLog(sh));
    return sh;
  }
  function program(gl, vs, fs) {
    const p = gl.createProgram(); gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fs)); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error("program link: " + gl.getProgramInfoLog(p));
    return p;
  }
  function initGL(canvas) {
    const gl = canvas.getContext("webgl2", { antialias: true, alpha: false, depth: false, stencil: false, premultipliedAlpha: false });
    if (!gl) return null;
    const sky = program(gl, VS_FULL, FS_SKY), splat = program(gl, VS_SPLAT, FS_SPLAT), overlay = program(gl, VS_FULL, FS_OVERLAY);
    const loc = (p, names) => { const out = {}; names.forEach(n => out[n] = gl.getUniformLocation(p, n)); return out; };
    const fullBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, fullBuf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const fullVao = gl.createVertexArray(); gl.bindVertexArray(fullVao); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const cornerBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, cornerBuf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const instBuf = gl.createBuffer(), splatVao = gl.createVertexArray(); gl.bindVertexArray(splatVao); gl.bindBuffer(gl.ARRAY_BUFFER, cornerBuf); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, instBuf); const stride = 80;
    for (let k = 0; k < 5; k++) { gl.enableVertexAttribArray(k + 1); gl.vertexAttribPointer(k + 1, 4, gl.FLOAT, false, stride, k * 16); gl.vertexAttribDivisor(k + 1, 1); }
    gl.bindVertexArray(null);
    const r = { gl, canvas, sky, splat, overlay, fullVao, splatVao, instBuf, skyU: loc(sky, ["uRight", "uUp", "uForward", "uZenith", "uHorizon", "uDeep", "uSunDir", "uSunColor", "uFogColor", "uTanHalfFov", "uAspect", "uExposure"]), splatU: loc(splat, ["uView", "uRes", "uFocal", "uSunDir"]), overlayU: loc(overlay, ["uFogStrength", "uVignette", "uAspect", "uTime", "uFogColor"]), pack: new Float32Array(0), idx: null, cloudId: null, cloudSource: null };
    return r;
  }

  function fillPack(renderer, cloud, cam) {
    const n = cloud.count;
    if (!renderer.idx || renderer.idx.length !== n) { renderer.idx = new Uint32Array(n); for (let i = 0; i < n; i++) renderer.idx[i] = i; renderer.pack = new Float32Array(n * 20); }
    const pack = renderer.pack, idx = renderer.idx, { centers, colors, opacity, covs, normals, flags } = cloud;
    const { eye, forward } = cam;
    const z = new Float32Array(n), keep = new Uint8Array(n);
    let visible = 0;
    for (let i = 0; i < n; i++) {
      if (flags[i] === F_ATMOSPHERE) continue;
      const o = i * 3;
      const dz = forward[0] * (centers[o] - eye[0]) + forward[1] * (centers[o + 1] - eye[1]) + forward[2] * (centers[o + 2] - eye[2]);
      if (dz <= 0.07) continue;
      // Legacy fog / puff leftovers: drop very large semi-transparent blobs.
      const c6 = i * 6;
      const maxCov = Math.max(covs[c6], covs[c6 + 3], covs[c6 + 5]);
      if (flags[i] === 0 && opacity[i] < 0.24 && maxCov > 0.0049) continue;
      z[i] = dz; keep[i] = 1; renderer.idx[visible++] = i;
    }
    const order = Array.from(renderer.idx.subarray(0, visible)).sort((a, b) => z[b] - z[a]);
    pack.fill(0, 0, visible * 20);
    for (let s = 0; s < visible; s++) {
      const i = order[s], p = s * 20, c3 = i * 3, c6 = i * 6;
      pack[p] = centers[c3]; pack[p + 1] = centers[c3 + 1]; pack[p + 2] = centers[c3 + 2]; pack[p + 3] = covs[c6];
      pack[p + 4] = covs[c6 + 1]; pack[p + 5] = covs[c6 + 2]; pack[p + 6] = covs[c6 + 3]; pack[p + 7] = covs[c6 + 4];
      pack[p + 8] = covs[c6 + 5]; pack[p + 9] = 0; pack[p + 10] = flags[i]; pack[p + 11] = 0;
      pack[p + 12] = colors[c3]; pack[p + 13] = colors[c3 + 1]; pack[p + 14] = colors[c3 + 2]; pack[p + 15] = opacity[i];
      const nl = Math.hypot(normals[c3], normals[c3 + 1], normals[c3 + 2]);
      if (nl > 0.1) { pack[p + 16] = normals[c3]; pack[p + 17] = normals[c3 + 1]; pack[p + 18] = normals[c3 + 2]; pack[p + 19] = 1; } else { pack[p + 19] = 0; }
    }
    return visible;
  }

  function webglRender(renderer, terrain, cloud, stateTerrain) {
    const { gl, canvas } = renderer;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const cssW = Math.max(320, canvas.clientWidth || 900), cssH = Math.max(260, Math.round(cssW * 0.56));
    const W = Math.round(cssW * dpr), H = Math.round(cssH * dpr);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    canvas.style.height = cssH + "px";
    renderer.cloudId = cloud.id; renderer.cloudSource = cloud.source;
    const cam = buildCamera(stateTerrain, terrain, W, H);
    const light = lightFor(terrain);
    const tanHalf = Math.tan(cam.fov * Math.PI / 360);
    gl.viewport(0, 0, W, H);
    gl.disable(gl.BLEND);
    gl.clearColor(0.02, 0.025, 0.03, 1); gl.clear(gl.COLOR_BUFFER_BIT);
    // 1) procedural sky
    gl.useProgram(renderer.sky); gl.bindVertexArray(renderer.fullVao);
    gl.uniform3fv(renderer.skyU.uRight, cam.right); gl.uniform3fv(renderer.skyU.uUp, cam.up); gl.uniform3fv(renderer.skyU.uForward, cam.forward);
    gl.uniform3fv(renderer.skyU.uZenith, light.zenith); gl.uniform3fv(renderer.skyU.uHorizon, light.horizon); gl.uniform3fv(renderer.skyU.uDeep, light.deep);
    gl.uniform3fv(renderer.skyU.uSunDir, light.sunDir); gl.uniform3fv(renderer.skyU.uSunColor, light.sunColor); gl.uniform3fv(renderer.skyU.uFogColor, light.fogColor);
    gl.uniform1f(renderer.skyU.uTanHalfFov, tanHalf); gl.uniform1f(renderer.skyU.uAspect, W / H); gl.uniform1f(renderer.skyU.uExposure, light.exposure);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    // 2) all anisotropic splats, back-to-front premultiplied alpha
    const n = fillPack(renderer, cloud, cam);
    if (n > 0) {
      gl.enable(gl.BLEND); gl.blendEquation(gl.FUNC_ADD); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.useProgram(renderer.splat); gl.bindVertexArray(renderer.splatVao); gl.bindBuffer(gl.ARRAY_BUFFER, renderer.instBuf);
      gl.bufferData(gl.ARRAY_BUFFER, renderer.pack.subarray(0, n * 20), gl.DYNAMIC_DRAW);
      gl.uniformMatrix4fv(renderer.splatU.uView, false, cam.view); gl.uniform2f(renderer.splatU.uRes, W, H);
      gl.uniform1f(renderer.splatU.uFocal, cam.focal); gl.uniform3fv(renderer.splatU.uSunDir, light.sunDir);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, n);
    }
    // 3) cinematic mist + vignette overlay
    gl.useProgram(renderer.overlay); gl.bindVertexArray(renderer.fullVao); gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    const fogColorSrgb = light.fogColor.map(v => Math.pow(Math.max(0, Math.min(1, v)), 1 / 2.2));
    gl.uniform1f(renderer.overlayU.uFogStrength, light.fogStrength); gl.uniform1f(renderer.overlayU.uVignette, 0.34);
    gl.uniform1f(renderer.overlayU.uAspect, W / H); gl.uniform1f(renderer.overlayU.uTime, performance.now() / 1000);
    gl.uniform3fv(renderer.overlayU.uFogColor, fogColorSrgb);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.bindVertexArray(null); gl.disable(gl.BLEND);
    return { mode: "webgl2", count: n, total: cloud.count, ms: 0 };
  }

  function parseShaderError(renderer) {
    try { if (renderer && renderer.gl && renderer.gl.isContextLost()) return true; } catch (e) { /* ignore */ }
    return false;
  }

  /* ------------------------------------------------------------ Canvas2D fallback */
  function fallback2D(canvas, terrain, cloud, st) {
    const dpr = Math.min(1.5, window.devicePixelRatio || 1), w = Math.max(320, canvas.clientWidth || 900), h = Math.max(240, Math.round(w * 0.56));
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); canvas.style.height = h + "px";
    const ctx = canvas.getContext("2d"); if (!ctx) return { mode: "none", count: 0 };
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const bg = ctx.createLinearGradient(0, 0, 0, h); bg.addColorStop(0, "#0c1a28"); bg.addColorStop(0.55, "#102836"); bg.addColorStop(1, "#050b12"); ctx.fillStyle = bg; ctx.fillRect(0, 0, w, h);
    const cam = buildCamera(st, terrain, w, h), light = lightFor(terrain), glow = ctx.createRadialGradient(w * 0.55, h * 0.23, 2, w * 0.55, h * 0.23, w * 0.35);
    glow.addColorStop(0, "rgba(240,210,160,.28)"); glow.addColorStop(1, "rgba(0,0,0,0)"); ctx.fillStyle = glow; ctx.fillRect(0, 0, w, h);
    const { centers, colors, opacity, covs, flags } = cloud; const arr = [];
    for (let i = 0; i < cloud.count; i++) {
      if (flags[i] === F_ATMOSPHERE) continue;
      const x = centers[i * 3] - cam.eye[0], y = centers[i * 3 + 1] - cam.eye[1], z = centers[i * 3 + 2] - cam.eye[2];
      const cz = cam.forward[0] * x + cam.forward[1] * y + cam.forward[2] * z; if (cz < 0.08) continue;
      const cx = cam.right[0] * x + cam.right[1] * y + cam.right[2] * z, cy = cam.up[0] * x + cam.up[1] * y + cam.up[2] * z;
      const sx = w * 0.5 + cam.focal * cx / cz, sy = h * 0.5 - cam.focal * cy / cz;
      if (sx < -80 || sx > w + 80 || sy < -80 || sy > h + 80) continue;
      arr.push({ z: cz, sx, sy, i });
    }
    arr.sort((a, b) => b.z - a.z);
    const stride = Math.max(1, Math.ceil(arr.length / 5200));
    for (let k = 0; k < arr.length; k += stride) {
      const it = arr[k], i = it.i, c3 = i * 3, c6 = i * 6, z = it.z;
      const fx = cam.focal / z, fy = cam.focal / z, x = (it.sx - w * 0.5) / fx, y = -(it.sy - h * 0.5) / fy;
      const j0x = fx, j0z = -fx * x / z, j1y = fy, j1z = -fy * y / z;
      // Ccam = V Cw V^T; J = [[fx,0,-fx*x/z],[0,fy,-fy*y/z]]
      const V = [cam.right, cam.up, cam.forward];
      const cc = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
      for (let a = 0; a < 3; a++) for (let b = 0; b < 3; b++) {
        let s = 0; for (let u = 0; u < 3; u++) for (let v = 0; v < 3; v++) {
          const cuv = covs[c6 + (u === 0 ? (v === 0 ? 0 : v === 1 ? 1 : 2) : u === 1 ? (v === 0 ? 1 : v === 1 ? 3 : 4) : (v === 0 ? 2 : v === 1 ? 4 : 5))];
          s += V[a][u] * cuv * V[b][v];
        } cc[a][b] = s;
      }
      const j = [[fx, 0, j0z], [0, fy, j1z]];
      let A = 0.3, B = 0, C = 0.3;
      for (let a = 0; a < 2; a++) for (let b = 0; b < 2; b++) {
        let s = 0; for (let u = 0; u < 3; u++) for (let v = 0; v < 3; v++) s += j[a][u] * cc[u][v] * j[b][v];
        if (a === 0 && b === 0) A += s; else if (a === 0 && b === 1) B += s; else if (a === 1 && b === 1) C += s;
      }
      let r = Math.sqrt(Math.max(A, C)) * 3.15;
      const op = opacity[i] * 0.8, col = colors;
      const rg = ctx.createRadialGradient(it.sx, it.sy, 0, it.sx, it.sy, Math.max(1.2, r)); const cr = Math.round(col[c3] * 255), cg = Math.round(col[c3 + 1] * 255), cb = Math.round(col[c3 + 2] * 255);
      rg.addColorStop(0, `rgba(${cr},${cg},${cb},${Math.min(0.9, op)})`); rg.addColorStop(0.55, `rgba(${cr},${cg},${cb},${op * 0.42})`); rg.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = rg; ctx.beginPath(); ctx.arc(it.sx, it.sy, Math.max(1.2, r), 0, Math.PI * 2); ctx.fill();
    }
    const vg = ctx.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.35, w / 2, h / 2, Math.max(w, h) * 0.72); vg.addColorStop(0, "rgba(0,0,0,0)"); vg.addColorStop(1, "rgba(0,0,0,.62)"); ctx.fillStyle = vg; ctx.fillRect(0, 0, w, h);
    return { mode: "canvas2d", count: arr.length, total: cloud.count, ms: 0 };
  }

  function render(canvas, stateTerrain, terrain, cloud) {
    if (!canvas || !terrain) return null;
    if (!cloud || !cloud.count) { try { cloud = previewCloud(terrain); } catch (e) { return null; } }
    const started = performance.now();
    let stats;
    try {
      if (!canvas.__terrainGL) {
        canvas.__terrainGL = initGL(canvas);
        if (canvas.__terrainGL && parseShaderError(canvas.__terrainGL)) canvas.__terrainGL = null;
      }
      let r = canvas.__terrainGL;
      if (r) {
        try {
          if (!r.cloudId || r.cloudId !== cloud.id || r.cloudSource !== cloud.source) { /* buffers keyed by cloud; fillPack rebuilds when count differs */ }
          stats = webglRender(r, terrain, cloud, stateTerrain);
        } catch (glErr) {
          console.warn("terrain WebGL failed, fallback to Canvas2D:", glErr);
          const saved = r; canvas.__terrainGL = null;
          try { const lose = saved.gl.getExtension("WEBGL_lose_context"); if (lose) lose.loseContext(); } catch (e) { /* ignore */ }
          // A canvas that already owns a WebGL context cannot also provide 2D.
          // Swap in a fresh canvas so the fallback image can still paint.
          try {
            const fresh = document.createElement("canvas");
            fresh.id = canvas.id; fresh.className = canvas.className; fresh.title = canvas.title;
            if (canvas.parentNode) canvas.parentNode.replaceChild(fresh, canvas);
            stats = fallback2D(fresh, terrain, cloud, stateTerrain);
          } catch (e2) { stats = { mode: "error", count: 0, total: cloud.count || 0 }; }
        }
      } else stats = fallback2D(canvas, terrain, cloud, stateTerrain);
    } catch (err) {
      console.warn("terrain preview render failed:", err);
      try { stats = fallback2D(canvas, terrain, cloud, stateTerrain); } catch (e2) { stats = { mode: "error", count: 0, total: cloud.count || 0 }; }
    }
    stats = stats || { mode: "none", count: 0, total: cloud.count || 0 };
    stats.ms = Math.round((performance.now() - started) * 10) / 10;
    stats.renderer = "full-3dgs-v2";
    const now = performance.now();
    if (lastFrameAt) { frameSamples = frameSamples * 0.85 + (1000 / Math.max(1, now - lastFrameAt)) * 0.15; }
    lastFrameAt = now; stats.fps = Math.round(frameSamples || 0);
    state.lastStats = stats;
    stateTerrain.lastStats = stats;
    const statsEl = document.getElementById("terrain-render-stats");
    if (statsEl) {
      statsEl.textContent = `${stats.mode === "webgl2" ? "WEBGL2" : stats.mode === "canvas2d" ? "CANVAS2D FALLBACK" : stats.mode.toUpperCase()} · ${stats.count}/${stats.total} 高斯已绘制 · ${stats.ms} ms${stats.mode === "webgl2" ? ` · ~${stats.fps} fps` : ""}`;
      statsEl.title = stats.mode === "webgl2" ? "全量 PLY + 三维各向异性协方差投影 + 前景alpha合成" : "当前设备未启用 WebGL2，显示降级预览";
    }
    return stats;
  }

  return { parsePly, previewCloud, render, PRESETS, sampleState: state, lightFor, buildCamera };
})();
window.TerrainVisual = TerrainVisual;
