import { useEffect, useLayoutEffect, useMemo, useRef, type MutableRefObject, type PointerEvent } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import * as THREE from "three";
import { FAN_COLORS, fmtK, type FanModel } from "./fan";

// scene units: the fan is W wide (years), H tall (S$), D deep
const W = 4, H = 2.3, D = 0.7, SAMPLES = 48;
const FOV = 30, BASE_YAW = -0.36, SWAY = 0.045, TILT_YAW = 0.14, TILT_PITCH = 0.06;

type Label = { key: string; kind: "end" | "year" | "target"; at: THREE.Vector3; name?: string; text: string };

function strip(a: THREE.Vector3[], b: THREE.Vector3[]) {
  const pos = new Float32Array(a.length * 6);
  const idx: number[] = [];
  a.forEach((p, i) => {
    pos.set([p.x, p.y, p.z, b[i].x, b[i].y, b[i].z], i * 6);
    if (i < a.length - 1) idx.push(i * 2, i * 2 + 1, i * 2 + 2, i * 2 + 1, i * 2 + 3, i * 2 + 2);
  });
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.setIndex(idx);
  return g;
}

function sheet(a: THREE.Vector3[], b: THREE.Vector3[], color: string, opacity: number) {
  return new THREE.Mesh(strip(a, b), new THREE.MeshBasicMaterial({ color, opacity, transparent: true, side: THREE.DoubleSide, depthWrite: false }));
}

function polyline(pts: THREE.Vector3[], color: string, opacity: number, dashed = false) {
  const g = new THREE.BufferGeometry().setFromPoints(pts);
  const mat = dashed
    ? new THREE.LineDashedMaterial({ color, opacity, transparent: true, dashSize: 0.07, gapSize: 0.05 })
    : new THREE.LineBasicMaterial({ color, opacity, transparent: true });
  const l = new THREE.Line(g, mat);
  if (dashed) l.computeLineDistances();
  return l;
}

/** The whole fan as plain three.js objects (static once built), plus the points the HTML labels hang on. */
function buildFan(m: FanModel) {
  const group = new THREE.Group();
  const x = (year: number) => -W / 2 + (W * year) / m.years;
  const y = (v: number) => (H * v) / m.max;
  const zf = D / 2, zb = -D / 2;
  const curve = (key: "p10" | "p50" | "p90") =>
    new THREE.CatmullRomCurve3(m.pts.map((p) => new THREE.Vector3(x(p.year), y(p[key]), 0)), false, "centripetal").getPoints(SAMPLES);
  const at = (pts: THREE.Vector3[], z: number) => pts.map((p) => new THREE.Vector3(p.x, p.y, z));
  const lo = curve("p10"), mid = curve("p50"), hi = curve("p90");
  const { accent, neutral, warn, grid } = FAN_COLORS;

  // floor: one faint line per year, so depth reads without a busy grid
  for (const p of m.pts) group.add(polyline([new THREE.Vector3(x(p.year), 0, zb - 0.15), new THREE.Vector3(x(p.year), 0, zf + 0.15)], grid, p.year % 5 === 0 ? 0.16 : 0.07));
  group.add(polyline([new THREE.Vector3(-W / 2, 0, zf + 0.15), new THREE.Vector3(W / 2, 0, zf + 0.15)], grid, 0.16));
  group.add(polyline([new THREE.Vector3(-W / 2, 0, zb - 0.15), new THREE.Vector3(W / 2, 0, zb - 0.15)], grid, 0.07));

  // the p10 to p90 range as a translucent block
  group.add(sheet(at(lo, zb), at(hi, zb), accent, 0.07));
  group.add(sheet(at(lo, zf), at(lo, zb), accent, 0.1));
  group.add(sheet(at(mid, zf), at(mid, zb), accent, 0.16));
  group.add(sheet(at(hi, zf), at(hi, zb), accent, 0.22));
  group.add(sheet(at(lo, zf), at(hi, zf), accent, 0.16));
  const e = SAMPLES;
  group.add(sheet([new THREE.Vector3(W / 2, lo[e].y, zf), new THREE.Vector3(W / 2, lo[e].y, zb)], [new THREE.Vector3(W / 2, hi[e].y, zf), new THREE.Vector3(W / 2, hi[e].y, zb)], accent, 0.12));
  group.add(polyline(at(hi, zf), accent, 0.55));
  group.add(polyline(at(lo, zf), accent, 0.4));
  group.add(polyline(at(hi, zb), accent, 0.2));

  // middle outcome: the one bright line
  const tube = new THREE.Mesh(
    new THREE.TubeGeometry(new THREE.CatmullRomCurve3(at(mid, zf), false, "centripetal"), SAMPLES * 2, 0.016, 8),
    new THREE.MeshBasicMaterial({ color: "#8cf0c0" }),
  );
  group.add(tube);

  if (m.hasDeposited) group.add(polyline(m.pts.map((p) => new THREE.Vector3(x(p.year), y(p.deposited as number), zf + 0.01)), neutral, 0.9, true));

  const labels: Label[] = m.yearTicks.map((t) => ({ key: `y${t.year}`, kind: "year", at: new THREE.Vector3(x(t.year), 0, zf + 0.15), text: t.label }));
  const end = m.pts[m.pts.length - 1];
  labels.push(
    { key: "good", kind: "end", at: new THREE.Vector3(W / 2, y(end.p90), zf), name: "Good", text: fmtK(end.p90) },
    { key: "middle", kind: "end", at: new THREE.Vector3(W / 2, y(end.p50), zf), name: "Middle", text: fmtK(end.p50) },
    { key: "poor", kind: "end", at: new THREE.Vector3(W / 2, y(end.p10), zf), name: "Poor", text: fmtK(end.p10) },
  );
  if (m.target) {
    const ty = y(m.target);
    const a = [new THREE.Vector3(-W / 2, ty, zf), new THREE.Vector3(W / 2, ty, zf)];
    group.add(sheet(a, at(a, zb), warn, 0.1));
    group.add(polyline(a, warn, 0.8));
    labels.push({ key: "target", kind: "target", at: new THREE.Vector3(-W / 2, ty, zf), name: "Target", text: fmtK(m.target) });
  }
  return { group, labels };
}

function disposeTree(root: THREE.Object3D) {
  root.traverse((o) => {
    const obj = o as THREE.Mesh;
    obj.geometry?.dispose();
    const mat = obj.material;
    if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose();
  });
}

function Fan({ built, pointer, els, labelPx, onReady }: {
  built: ReturnType<typeof buildFan>; pointer: MutableRefObject<{ x: number; y: number }>;
  els: MutableRefObject<(HTMLSpanElement | null)[]>; labelPx: number; onReady?: () => void;
}) {
  const told = useRef(false);
  const tall = useRef(1);
  const rig = useRef<THREE.Group>(null);
  const grow = useRef(0);
  const v = useMemo(() => new THREE.Vector3(), []);
  const { camera, size } = useThree();

  // fit the fan into the space left of the end labels, whatever the panel's shape
  useLayoutEffect(() => {
    const cam = camera as THREE.PerspectiveCamera;
    const tan = Math.tan(THREE.MathUtils.degToRad(FOV / 2));
    const aspect = size.width / size.height;
    const free = Math.max(0.45, 1 - (labelPx + 12) / size.width);
    const dTall = (H * 1.3) / (2 * tan);
    // wide panels stretch the time axis rather than leave the fan small in the middle
    const sx = Math.max(1, Math.min(1.9, (2 * dTall * tan * aspect * free) / (W * 1.2)));
    const d = Math.max(dTall, (W * sx * 1.2) / free / (2 * tan * aspect));
    // narrow panels do the opposite and use the spare height
    const sy = Math.min(1.45, d / dTall);
    tall.current = sy;
    cam.position.set(0, H * sy * 0.5 + 0.5, d);
    cam.lookAt(0, H * sy * 0.43, 0);
    cam.updateProjectionMatrix();
    if (rig.current) {
      rig.current.scale.x = sx;
      rig.current.position.x = -((1 - free) * 2 * d * tan * aspect) / 2;
    }
  }, [camera, size, labelPx]);

  useFrame((state, dt) => {
    const g = rig.current;
    if (!g) return;
    if (!told.current) { told.current = true; onReady?.(); }
    const step = Math.min(dt, 0.05);
    grow.current = Math.min(1, grow.current + step / 0.9);
    g.scale.y = Math.max(0.001, 1 - Math.pow(1 - grow.current, 3)) * tall.current;
    const yaw = BASE_YAW + Math.sin(state.clock.elapsedTime * 0.45) * SWAY + pointer.current.x * TILT_YAW;
    const pitch = pointer.current.y * TILT_PITCH;
    const k = 1 - Math.exp(-step * 5);
    g.rotation.y += (yaw - g.rotation.y) * k;
    g.rotation.x += (pitch - g.rotation.x) * k;
    g.updateWorldMatrix(true, false);

    // HTML labels follow their 3D anchor; end labels are kept from overlapping
    let lastEndY = -Infinity;
    built.labels.forEach((l, i) => {
      const el = els.current[i];
      if (!el) return;
      v.copy(l.at).applyMatrix4(g.matrixWorld).project(camera);
      const px = (v.x * 0.5 + 0.5) * size.width;
      let py = (-v.y * 0.5 + 0.5) * size.height;
      if (l.kind === "end") { py = Math.max(py, lastEndY + 17); lastEndY = py; }
      const shift = l.kind === "year" ? "translate(-50%, 6px)" : l.kind === "end" ? "translate(8px, -50%)" : "translate(0, -120%)";
      el.style.transform = `translate3d(${px.toFixed(1)}px, ${py.toFixed(1)}px, 0) ${shift}`;
      el.style.opacity = "1";
    });
  });

  return (
    <group ref={rig} rotation={[0, BASE_YAW, 0]} scale={[1, 0.001, 1]}>
      <primitive object={built.group} />
    </group>
  );
}

/** The goal projection as a 3D fan. Renders only while `active` (on screen and the window visible). */
export default function GoalFan3D({ model, active, compact, onReady }: { model: FanModel; active: boolean; compact: boolean; onReady?: () => void }) {
  const built = useMemo(() => buildFan(model), [model]);
  useEffect(() => () => disposeTree(built.group), [built]);
  const pointer = useRef({ x: 0, y: 0 });
  const els = useRef<(HTMLSpanElement | null)[]>([]);
  const clamp = (n: number) => Math.max(-1, Math.min(1, n));
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== "mouse") return;
    const r = e.currentTarget.getBoundingClientRect();
    pointer.current = { x: clamp(((e.clientX - r.left) / r.width - 0.5) * 2), y: clamp(((e.clientY - r.top) / r.height - 0.5) * 2) };
  };

  return (
    <div className="absolute inset-0" onPointerMove={onMove} onPointerLeave={() => { pointer.current = { x: 0, y: 0 }; }}>
      <Canvas frameloop={active ? "always" : "never"} dpr={[1, 1.5]} camera={{ fov: FOV, near: 0.1, far: 60 }}
        gl={{ antialias: true, alpha: true, powerPreference: "low-power" }} aria-hidden>
        <Fan built={built} pointer={pointer} els={els} labelPx={compact ? 96 : 108} onReady={onReady} />
      </Canvas>
      <div className="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden>
        {built.labels.map((l, i) => (
          <span key={l.key} ref={(el) => { els.current[i] = el; }} style={{ opacity: 0 }}
            className={`absolute top-0 left-0 whitespace-nowrap leading-none transition-opacity duration-500 ${l.kind === "year" ? "num text-[10px] text-faint" : "text-[11px]"}`}>
            {l.name && <span className={`mr-1.5 ${l.kind === "target" ? "text-warn" : "text-dim"}`}>{l.name}</span>}
            <span className={l.kind === "year" ? "" : `num font-medium ${l.key === "middle" ? "text-accent" : l.kind === "target" ? "text-warn" : "text-fg"}`}>{l.text}</span>
          </span>
        ))}
      </div>
    </div>
  );
}
