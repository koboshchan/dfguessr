const PI = Math.PI;
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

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
    uniform sampler2D photo;
    uniform vec2 extent;
    uniform vec2 angle;
    varying vec2 screen;
    void main() {
      vec3 ray = normalize(vec3(screen * extent, 1.));
      float c = cos(angle.y), s = sin(angle.y);
      ray = vec3(ray.x, c * ray.y + s * ray.z, -s * ray.y + c * ray.z);
      float u = fract(.5 + (atan(ray.x, ray.z) + angle.x) / 6.28318530718);
      float v = .5 - asin(clamp(ray.y, -1., 1.)) / 3.14159265359;
      gl_FragColor = texture2D(photo, vec2(u, v));
    }`);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const corner = gl.getAttribLocation(program, 'corner');
  gl.enableVertexAttribArray(corner);
  gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  const extent = gl.getUniformLocation(program, 'extent');
  const angle = gl.getUniformLocation(program, 'angle');
  let yaw = 0, pitch = 0, fov = 56, dragging = null, ready = false;

  function draw() {
    const scale = Math.min(2, window.devicePixelRatio || 1);
    const width = Math.max(1, Math.round(canvas.clientWidth * scale));
    const height = Math.max(1, Math.round(canvas.clientHeight * scale));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    gl.viewport(0, 0, width, height);
    if (!ready) {
      gl.clearColor(.11, .15, .13, 1);
      gl.clear(gl.COLOR_BUFFER_BIT);
      return;
    }
    const t = Math.tan(fov * PI / 360);
    const aspect = width / height;
    gl.uniform2f(extent, t * Math.max(1, aspect), t * Math.max(1, 1 / aspect));
    gl.uniform2f(angle, yaw, pitch);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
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
    async load(url) {
      const image = new Image();
      image.src = url;
      await image.decode();
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, image);
      if (gl.getError() !== gl.NO_ERROR) throw Error('The browser could not render the panorama.');
      yaw = 0;
      pitch = 0;
      fov = 56;
      ready = true;
      draw();
    }
  };
}
