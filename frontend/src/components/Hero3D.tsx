/** A small 3D hotel for the public pages. Loaded lazily so the rest of the app never pays for three.js.
 *  It follows the pointer a little, floats, and holds still for people who ask for reduced motion. */
import { Canvas, useFrame } from "@react-three/fiber";
import { useMemo, useRef } from "react";
import type { Group } from "three";

type Block = { x: number; z: number; w: number; h: number; d: number };
const BLOCKS: Block[] = [
  { x: 0, z: 0, w: 1.5, h: 4.2, d: 1.5 },
  { x: -1.9, z: 0.2, w: 1.1, h: 2.6, d: 1.2 },
  { x: 1.9, z: -0.1, w: 1.1, h: 3.1, d: 1.2 },
  { x: -3.2, z: -0.6, w: 0.9, h: 1.6, d: 0.9 },
  { x: 3.2, z: -0.5, w: 0.9, h: 1.9, d: 0.9 },
];

/** Rows of lit windows on the front of a block. */
function Windows({ b, glow }: { b: Block; glow: string }) {
  const cells = useMemo(() => {
    const out: [number, number, boolean][] = [];
    const cols = Math.max(2, Math.round(b.w / 0.4));
    const rows = Math.max(2, Math.round(b.h / 0.5));
    for (let r = 0; r < rows; r++)
      for (let c = 0; c < cols; c++) out.push([((c + 0.5) / cols - 0.5) * b.w * 0.8, 0.35 + (r / rows) * (b.h - 0.7), (r * 7 + c * 3 + Math.round(b.h * 10)) % 4 !== 0]);
    return out;
  }, [b]);
  return (
    <>
      {cells.map(([x, y, lit], i) => (
        <mesh key={i} position={[x, y, b.d / 2 + 0.012]}>
          <planeGeometry args={[0.16, 0.22]} />
          <meshStandardMaterial color={lit ? glow : "#1b2a41"} emissive={lit ? glow : "#000"} emissiveIntensity={lit ? 0.9 : 0} />
        </mesh>
      ))}
    </>
  );
}

function Hotel({ color, glow, still }: { color: string; glow: string; still: boolean }) {
  const group = useRef<Group>(null);
  useFrame(({ clock, pointer }) => {
    const g = group.current;
    if (!g || still) return;
    const t = clock.elapsedTime;
    g.rotation.y += ((-0.45 + pointer.x * 0.5 + Math.sin(t * 0.4) * 0.12) - g.rotation.y) * 0.05;
    g.rotation.x += ((pointer.y * -0.12) - g.rotation.x) * 0.05;
    g.position.y = -1.9 + Math.sin(t * 0.9) * 0.08;
  });
  return (
    <group ref={group} position={[0, -1.9, 0]} rotation={[0, -0.45, 0]}>
      <mesh position={[0, -0.06, 0]}>
        <boxGeometry args={[8.4, 0.12, 3.4]} />
        <meshStandardMaterial color="#0b1424" roughness={0.6} />
      </mesh>
      {BLOCKS.map((b) => (
        <group key={b.x} position={[b.x, 0, b.z]}>
          <mesh position={[0, b.h / 2, 0]}>
            <boxGeometry args={[b.w, b.h, b.d]} />
            <meshStandardMaterial color={color} roughness={0.35} metalness={0.25} />
          </mesh>
          <mesh position={[0, b.h + 0.04, 0]}>
            <boxGeometry args={[b.w + 0.08, 0.08, b.d + 0.08]} />
            <meshStandardMaterial color={glow} emissive={glow} emissiveIntensity={0.5} />
          </mesh>
          <Windows b={b} glow={glow} />
        </group>
      ))}
    </group>
  );
}

export default function Hero3D({ color, glow = "#f2cf7a" }: { color: string; glow?: string }) {
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <Canvas aria-hidden camera={{ position: [0, 0.8, 12], fov: 42 }} dpr={[1, 1.5]} frameloop={still ? "demand" : "always"}>
      <ambientLight intensity={0.7} />
      <directionalLight position={[4, 6, 5]} intensity={1.7} />
      <pointLight position={[-4, 2, 3]} intensity={18} color={glow} />
      <Hotel color={color} glow={glow} still={still} />
    </Canvas>
  );
}
