import { useEffect, useLayoutEffect, useMemo, useRef, type MutableRefObject } from "react";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import * as THREE from "three";
import { arcs, GROUP_COLORS, holdingColor, type Allocation } from "./alloc";

// rings lie flat; the camera looks down at them at an angle
const OUTER = [1.02, 1.48, 0.26] as const;  // holdings: inner radius, outer radius, height
const INNER = [0.6, 0.92, 0.2] as const;   // groups
const TARGET_R = 1.66;
const FOV = 32, SPIN = 0.07, LIFT = 0.1;

type Seg = { key: string; mesh: THREE.Mesh; edges: THREE.LineSegments; mid: number; ring: "outer" | "inner"; group: string };

function sector(r0: number, r1: number, a0: number, a1: number, h: number) {
  const s = new THREE.Shape();
  const steps = Math.max(4, Math.ceil(((a1 - a0) / (Math.PI * 2)) * 96));
  // angle 0 at 12 o'clock, clockwise when seen from above
  const pt = (r: number, a: number) => new THREE.Vector2(Math.sin(a) * r, Math.cos(a) * r);
  s.moveTo(pt(r1, a0).x, pt(r1, a0).y);
  for (let i = 1; i <= steps; i++) { const p = pt(r1, a0 + ((a1 - a0) * i) / steps); s.lineTo(p.x, p.y); }
  for (let i = steps; i >= 0; i--) { const p = pt(r0, a0 + ((a1 - a0) * i) / steps); s.lineTo(p.x, p.y); }
  const g = new THREE.ExtrudeGeometry(s, { depth: h, bevelEnabled: true, bevelThickness: 0.012, bevelSize: 0.008, bevelSegments: 2, curveSegments: 4 });
  g.rotateX(-Math.PI / 2); // shape plane -> floor (XZ), extruded upward
  return g;
}

function build(a: Allocation) {
  const group = new THREE.Group();
  const segs: Seg[] = [];
  const add = (key: string, ring: "outer" | "inner", grp: string, a0: number, a1: number, color: string, [r0, r1, h]: readonly number[]) => {
    const geo = sector(r0, r1, a0, a1, h);
    const c = new THREE.Color(color);
    const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({
      color: c, emissive: c, emissiveIntensity: ring === "outer" ? 0.22 : 0.32, metalness: 0.35, roughness: 0.38,
      transparent: true, opacity: ring === "outer" ? 0.9 : 0.78,
    }));
    mesh.userData.key = key;
    mesh.userData.pickable = true;
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geo, 30), new THREE.LineBasicMaterial({ color: c.clone().lerp(new THREE.Color("#ffffff"), 0.35), transparent: true, opacity: 0.55 }));
    const holder = new THREE.Group();
    holder.add(mesh, edges);
    group.add(holder);
    segs.push({ key, mesh, edges, mid: (a0 + a1) / 2, ring, group: grp });
  };
  for (const s of arcs(a.holdings, (h) => holdingColor(h, a.holdings), (h) => h.ticker)) add(s.key, "outer", s.item.group, s.a0, s.a1, s.color, OUTER);
  for (const s of arcs(a.groups, (g) => GROUP_COLORS[g.key] ?? "#9aa39f", (g) => `g:${g.key}`)) add(s.key, "inner", s.item.key, s.a0, s.a1, s.color, INNER);

  // target ring: the plan's mix as a thin glowing band just outside the holdings
  for (const s of arcs(a.target, (t) => GROUP_COLORS[t.key] ?? "#9aa39f", (t) => `t:${t.key}`)) {
    const curve = new THREE.EllipseCurve(0, 0, TARGET_R, TARGET_R, Math.PI / 2 - s.a0, Math.PI / 2 - s.a1, true, 0);
    const pts = curve.getPoints(96).map((p) => new THREE.Vector3(p.x, 0.02, -p.y));
    const tube = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 96, 0.014, 6),
      new THREE.MeshBasicMaterial({ color: s.color, transparent: true, opacity: 0.95 }));
    const glow = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 96, 0.05, 8),
      new THREE.MeshBasicMaterial({ color: s.color, transparent: true, opacity: 0.12, blending: THREE.AdditiveBlending, depthWrite: false }));
    group.add(tube, glow);
  }

  // floor: faint polar grid, so the rings read as standing on something
  const gridMat = new THREE.LineBasicMaterial({ color: "#ffffff", transparent: true, opacity: 0.06 });
  for (const r of [0.45, 0.95, 1.5, 1.95]) {
    const pts = new THREE.EllipseCurve(0, 0, r, r, 0, Math.PI * 2, false, 0).getPoints(128).map((p) => new THREE.Vector3(p.x, -0.01, p.y));
    group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), gridMat));
  }
  for (let i = 0; i < 12; i++) {
    const ang = (i / 12) * Math.PI * 2;
    group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(Math.sin(ang) * 0.45, -0.01, Math.cos(ang) * 0.45), new THREE.Vector3(Math.sin(ang) * 1.95, -0.01, Math.cos(ang) * 1.95)]), gridMat));
  }
  // only the slices take the pointer: lines and tubes would otherwise catch it first (lines pick within a whole unit)
  group.traverse((o) => { if (!o.userData.pickable) o.raycast = () => {}; });
  return { group, segs };
}

function dispose(root: THREE.Object3D) {
  root.traverse((o) => {
    const m = o as THREE.Mesh;
    m.geometry?.dispose();
    const mat = m.material;
    if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose();
  });
}

function Scene({ built, hover, setHover, center, onReady, spin }: {
  built: ReturnType<typeof build>; hover: string | null; setHover: (k: string | null) => void;
  center: MutableRefObject<HTMLDivElement | null>; onReady?: () => void; spin: boolean;
}) {
  const rig = useRef<THREE.Group>(null);
  const grow = useRef(0);
  const told = useRef(false);
  const v = useMemo(() => new THREE.Vector3(), []);
  const { camera, size } = useThree();

  useLayoutEffect(() => {
    const cam = camera as THREE.PerspectiveCamera;
    const tan = Math.tan(THREE.MathUtils.degToRad(FOV / 2));
    const need = 2.05;  // scene radius to keep in view
    const d = Math.max(need / tan, need / (tan * (size.width / size.height))) * 0.95;
    cam.position.set(0, d * 0.82, d * 0.57);
    cam.lookAt(0, -0.12, 0);
    cam.updateProjectionMatrix();
  }, [camera, size]);

  useFrame((_, dt) => {
    const g = rig.current;
    if (!g) return;
    if (!told.current) { told.current = true; onReady?.(); }
    const step = Math.min(dt, 0.05);
    grow.current = Math.min(1, grow.current + step / 1.1);
    const e = 1 - Math.pow(1 - grow.current, 3);
    g.scale.set(0.85 + 0.15 * e, Math.max(0.001, e), 0.85 + 0.15 * e);
    if (spin && !hover) g.rotation.y -= step * SPIN;
    const k = 1 - Math.exp(-step * 10);
    for (const s of built.segs) {
      const on = hover === s.key || hover === `g:${s.group}` && s.ring === "outer";
      const dim = hover != null && !on && hover !== s.key;
      const holder = s.mesh.parent!;
      const want = on ? LIFT : 0;
      const cur = holder.userData.lift ?? 0;
      const next = cur + (want - cur) * k;
      holder.userData.lift = next;
      holder.position.set(Math.sin(s.mid) * next * 0.6, next, -Math.cos(s.mid) * next * 0.6);
      const mat = s.mesh.material as THREE.MeshStandardMaterial;
      const target = dim ? 0.28 : s.ring === "outer" ? 0.9 : 0.78;
      mat.opacity += (target - mat.opacity) * k;
      mat.emissiveIntensity += ((on ? 0.6 : s.ring === "outer" ? 0.22 : 0.32) - mat.emissiveIntensity) * k;
      (s.edges.material as THREE.LineBasicMaterial).opacity = dim ? 0.15 : on ? 0.95 : 0.55;
    }
    // the centre readout sits over the middle of the ring wherever the camera puts it
    if (center.current) {
      v.set(0, 0.1, 0).project(camera);
      center.current.style.transform = `translate3d(${((v.x * 0.5 + 0.5) * size.width).toFixed(1)}px, ${((-v.y * 0.5 + 0.5) * size.height).toFixed(1)}px, 0) translate(-50%, -50%)`;
      center.current.style.opacity = "1";
    }
  });

  const pick = (e: ThreeEvent<PointerEvent>) => {
    e.stopPropagation();
    const k = (e.object as THREE.Mesh).userData.key;
    if (k) setHover(k);
  };
  return (
    <>
      <ambientLight intensity={0.55} />
      <directionalLight position={[2.5, 4, 3]} intensity={1.4} />
      <pointLight position={[-2.5, 1.5, -2]} intensity={6} color="#38bdf8" distance={8} />
      <pointLight position={[2.5, 1, 2.5]} intensity={4} color="#3ecf8e" distance={8} />
      <group ref={rig} onPointerOver={pick} onPointerDown={pick} onPointerOut={() => setHover(null)}>
        <primitive object={built.group} />
      </group>
    </>
  );
}

/** The allocation as glowing 3D rings. Renders only while `active`. Hover (or tap) a slice to lift it. */
export default function AllocRing3D({ data, active, hover, setHover, spin, centerRef, onReady }: {
  data: Allocation; active: boolean; hover: string | null; setHover: (k: string | null) => void; spin: boolean;
  centerRef: MutableRefObject<HTMLDivElement | null>; onReady?: () => void;
}) {
  const built = useMemo(() => build(data), [data]);
  useEffect(() => () => dispose(built.group), [built]);
  return (
    <Canvas frameloop={active ? "always" : "never"} dpr={[1, 1.5]} camera={{ fov: FOV, near: 0.1, far: 60 }}
      gl={{ antialias: true, alpha: true, powerPreference: "low-power" }} aria-hidden
      onPointerMissed={() => setHover(null)} style={{ touchAction: "pan-y" }}>
      <Scene built={built} hover={hover} setHover={setHover} center={centerRef} onReady={onReady} spin={spin} />
    </Canvas>
  );
}
