const PI = Math.PI;
const DETAIL_EXTENT = 1.06;
const FACE_NAMES = ['east', 'north', 'west', 'south', 'up', 'down'];
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

function visibleFaces(horizontal, vertical, yaw, pitch) {
  const faces = new Set();
  for (const sy of [0, -.5, .5, -1, 1]) {
    for (const sx of [0, -.5, .5, -1, 1]) {
      const y = sy * vertical;
      const up = Math.cos(pitch) * y + Math.sin(pitch);
      const forward = -Math.sin(pitch) * y + Math.cos(pitch);
      const right = sx * horizontal;
      const east = Math.cos(yaw) * forward - Math.sin(yaw) * right;
      const south = Math.sin(yaw) * forward + Math.cos(yaw) * right;
      const components = [east, -south, -east, south, up, -up];
      faces.add(components.indexOf(Math.max(...components)));
    }
  }
  return faces;
}

export function createPanorama(canvas, compass) {
  const gl = canvas.getContext('webgl', { alpha: false, antialias: false });
  if (!gl) throw Error('This browser needs WebGL to show the panorama.');
  const program = gl.createProgram();
  function shader(type, source) {
    const part = gl.createShader(type);
    gl.shaderSource(part, source);
    gl.compileShader(part);
    if (!gl.getShaderParameter(part, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(part));
    gl.attachShader(program, part);
    gl.deleteShader(part);
  }
  shader(gl.VERTEX_SHADER, `
    attribute vec2 corner;
    varying vec2 screen;
    void main() {
      screen = corner;
      gl_Position = vec4(corner, 0., 1.);
    }`);
  shader(gl.FRAGMENT_SHADER, `
    precision highp float;
    uniform sampler2D preview;
    uniform sampler2D east;
    uniform sampler2D north;
    uniform sampler2D west;
    uniform sampler2D south;
    uniform sampler2D up;
    uniform sampler2D down;
    uniform float loaded[6];
    uniform vec2 extent;
    uniform vec2 angle;
    varying vec2 screen;

    vec4 sampleFace(sampler2D image, float available, vec2 axes, float depth) {
      if (available == 0. || depth <= 0.) return vec4(0.);
      vec2 q = axes / depth;
      float boundary = max(abs(q.x), abs(q.y));
      if (boundary >= ${DETAIL_EXTENT}) return vec4(0.);
      float weight = smoothstep(0., .115, ${DETAIL_EXTENT} - boundary);
      vec2 uv = vec2(.5) + q * vec2(1., -1.) / ${DETAIL_EXTENT * 2};
      return vec4(texture2D(image, uv).rgb * weight, weight);
    }

    void main() {
      vec3 ray = normalize(vec3(screen * extent, 1.));
      float c = cos(angle.y), s = sin(angle.y);
      ray = vec3(ray.x, c * ray.y + s * ray.z, -s * ray.y + c * ray.z);
      c = cos(angle.x);
      s = sin(angle.x);
      ray = vec3(c * ray.x + s * ray.z, ray.y, -s * ray.x + c * ray.z);
      float u = fract(.5 + atan(ray.x, ray.z) / 6.28318530718);
      float v = .5 - asin(clamp(ray.y, -1., 1.)) / 3.14159265359;
      vec3 base = texture2D(preview, vec2(u, v)).rgb;
      vec4 sharp = sampleFace(east, loaded[0], ray.xy, ray.z)
                 + sampleFace(north, loaded[1], ray.zy, -ray.x)
                 + sampleFace(west, loaded[2], vec2(-ray.x, ray.y), -ray.z)
                 + sampleFace(south, loaded[3], vec2(-ray.z, ray.y), ray.x)
                 + sampleFace(up, loaded[4], vec2(ray.x, -ray.z), ray.y)
                 + sampleFace(down, loaded[5], vec2(ray.x, ray.z), -ray.y);
      gl_FragColor = vec4(mix(base, sharp.rgb / max(sharp.a, .0001), min(1., sharp.a)), 1.);
    }`);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const corner = gl.getAttribLocation(program, 'corner');
  gl.enableVertexAttribArray(corner);
  gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);

  function texture(unit) {
    const tex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return tex;
  }

  const preview = texture(0);
  const placeholder = texture(1);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255]));
  gl.uniform1i(gl.getUniformLocation(program, 'preview'), 0);
  FACE_NAMES.forEach((name, index) => {
    const unit = index + 1;
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, placeholder);
    gl.uniform1i(gl.getUniformLocation(program, name), unit);
  });
  const extent = gl.getUniformLocation(program, 'extent');
  const angle = gl.getUniformLocation(program, 'angle');
  const detailLoaded = gl.getUniformLocation(program, 'loaded[0]');
  const maxTextureSize = gl.getParameter(gl.MAX_TEXTURE_SIZE);
  let yaw = 0, pitch = 0, fov = 56, dragging = null, current;

  function release() {
    if (!current) return;
    current.controller.abort();
    current.textures.forEach((tex, index) => {
      if (!tex) return;
      gl.deleteTexture(tex);
      gl.activeTexture(gl.TEXTURE1 + index);
      gl.bindTexture(gl.TEXTURE_2D, placeholder);
    });
  }

  async function loadFace(photo, index) {
    photo.requested.add(index);
    let bitmap;
    let uploaded;
    try {
      const response = await fetch(photo.detail.faces[index], { signal: photo.controller.signal });
      if (!response.ok) throw Error('Panorama detail could not load.');
      bitmap = await createImageBitmap(await response.blob());
      if (photo !== current || photo.controller.signal.aborted) return;
      if (bitmap.width !== photo.detail.size || bitmap.height !== photo.detail.size) throw Error('Invalid panorama face size.');
      uploaded = texture(index + 1);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bitmap);
      if (gl.getError() !== gl.NO_ERROR) throw Error('Could not upload panorama detail.');
      photo.textures[index] = uploaded;
      photo.loaded[index] = 1;
      canvas.dataset.detailFaces = String(photo.textures.filter(Boolean).length);
      draw();
    } catch (error) {
      if (uploaded && !photo.textures[index]) {
        gl.deleteTexture(uploaded);
        gl.activeTexture(gl.TEXTURE1 + index);
        gl.bindTexture(gl.TEXTURE_2D, placeholder);
      }
      if (error.name !== 'AbortError') console.warn(error.message);
    } finally {
      bitmap?.close();
    }
  }

  function draw() {
    const scale = Math.min(2, window.devicePixelRatio || 1);
    const width = Math.max(1, Math.round(canvas.clientWidth * scale));
    const height = Math.max(1, Math.round(canvas.clientHeight * scale));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    gl.viewport(0, 0, width, height);
    if (!current?.ready) {
      gl.clearColor(.11, .15, .13, 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      return;
    }
    const t = Math.tan(fov * PI / 360);
    const aspect = width / height;
    const horizontal = t * Math.max(1, aspect);
    const vertical = t * Math.max(1, 1 / aspect);
    gl.uniform2f(extent, horizontal, vertical);
    gl.uniform2f(angle, yaw, pitch);
    gl.uniform1fv(detailLoaded, current.loaded);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (canvas.clientWidth && current.detail?.size <= maxTextureSize) {
      for (const index of visibleFaces(horizontal, vertical, yaw, pitch)) {
        if (!current.requested.has(index)) void loadFace(current, index);
      }
    }
    const degrees = (Math.round(yaw * 180 / PI) + 450) % 360;
    const directions = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
    compass.textContent = `${String(degrees).padStart(3, '0')}° ${directions[Math.round(degrees / 45) % 8]}`;
  }

  function look(dx, dy) {
    yaw = (yaw + dx) % (2 * PI);
    pitch = clamp(pitch + dy, -PI / 2, PI / 2);
    draw();
  }

  function zoom(delta) {
    fov = clamp(fov + delta, 24, 76);
    draw();
  }

  canvas.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !event.isPrimary) return;
    dragging = { id: event.pointerId, x: event.clientX, y: event.clientY };
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove', event => {
    if (dragging?.id !== event.pointerId) return;
    if (!event.buttons) return endDrag(event);
    const speed = fov / 56 * .004;
    look((dragging.x - event.clientX) * speed, (event.clientY - dragging.y) * speed);
    dragging.x = event.clientX;
    dragging.y = event.clientY;
  });
  function endDrag(event) {
    if (dragging?.id === event.pointerId) dragging = null;
  }
  canvas.addEventListener('pointerup', endDrag);
  canvas.addEventListener('pointercancel', endDrag);
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    zoom(Math.sign(event.deltaY) * 4);
  }, { passive: false });
  canvas.addEventListener('keydown', event => {
    const steps = { ArrowLeft: [-.12, 0], ArrowRight: [.12, 0], ArrowUp: [0, .12], ArrowDown: [0, -.12] };
    if (steps[event.key]) {
      event.preventDefault();
      look(...steps[event.key]);
    }
  });
  new ResizeObserver(draw).observe(canvas);
  return {
    zoom,
    async load(url, detail) {
      release();
      const photo = {
        detail, controller: new AbortController(), requested: new Set(),
        textures: [], loaded: new Float32Array(6), ready: false,
      };
      current = photo;
      canvas.dataset.detailFaces = '0';
      yaw = 0;
      pitch = 0;
      fov = 56;
      draw();
      const image = new Image();
      image.src = url;
      await image.decode();
      if (photo !== current) return;
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, preview);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
      if (gl.getError() !== gl.NO_ERROR) throw Error('The browser could not render the panorama.');
      photo.ready = true;
      draw();
    },
  };
}
