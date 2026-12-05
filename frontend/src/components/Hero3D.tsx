/** Decorative 3D backdrop for the public hotel page. Loaded lazily so the rest of the app never pays for three.js. */
import { Canvas, useFrame } from "@react-three/fiber";
import { useRef } from "react";
import type { Group } from "three";

const TOWERS: [number, number, number][] = [[-4.2, 1.6, 0], [-2.8, 2.8, -1], [-1.3, 2.1, 0.4], [0.2, 3.4, -0.8], [1.7, 2.4, 0.2], [3.1, 3, -0.6], [4.5, 1.8, 0.3]];

function Skyline({ color }: { color: string }) {
  const group = useRef<Group>(null);
  useFrame(({ clock }) => {
    if (group.current) group.current.rotation.y = Math.sin(clock.elapsedTime * 0.2) * 0.25;
  });
  return (
    <group ref={group} position={[0, -2, 0]}>
      {TOWERS.map(([x, height, z]) => (
        <mesh key={x} position={[x, height / 2, z]}>
          <boxGeometry args={[1, height, 1]} />
          <meshStandardMaterial color={color} roughness={0.35} metalness={0.2} />
        </mesh>
      ))}
    </group>
  );
}

export default function Hero3D({ color }: { color: string }) {
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <Canvas aria-hidden camera={{ position: [0, 1, 7], fov: 50 }} dpr={[1, 1.5]} frameloop={still ? "demand" : "always"}>
      <ambientLight intensity={0.8} />
      <directionalLight position={[3, 5, 4]} intensity={1.6} />
      <Skyline color={color} />
    </Canvas>
  );
}
