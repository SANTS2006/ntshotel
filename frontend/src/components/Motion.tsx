/** Scroll and pointer motion for the public websites. Everything is skipped for people who ask for reduced motion. */
import { motion, useReducedMotion, useScroll, useSpring, useTransform } from "framer-motion";
import { useRef, type ReactNode } from "react";

/** Fades and lifts its content in once, as it scrolls into view. `delay` staggers neighbours. */
export function Reveal({ children, delay = 0, y = 28, className = "", as = "div" }: { children: ReactNode; delay?: number; y?: number; className?: string; as?: "div" | "li" | "article" | "section" }) {
  const still = useReducedMotion();
  const Tag = motion[as];
  if (still) return <Tag className={className}>{children}</Tag>;
  return (
    <Tag className={className} initial={{ opacity: 0, y }} whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, margin: "0px 0px -8% 0px" }} transition={{ duration: 0.6, delay, ease: [0.22, 1, 0.36, 1] }}>
      {children}
    </Tag>
  );
}

/** A card that leans towards the pointer in 3D and lifts on hover. Touch screens just get the reveal. */
export function Tilt({ children, className = "", delay = 0 }: { children: ReactNode; className?: string; delay?: number }) {
  const still = useReducedMotion();
  const box = useRef<HTMLDivElement>(null);
  const lean = (e: React.PointerEvent) => {
    const el = box.current;
    if (!el || e.pointerType !== "mouse") return;
    const r = el.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width - 0.5;
    const y = (e.clientY - r.top) / r.height - 0.5;
    el.style.transform = `perspective(900px) rotateX(${(-y * 7).toFixed(2)}deg) rotateY(${(x * 9).toFixed(2)}deg) translateZ(0) scale(1.015)`;
  };
  const rest = () => { if (box.current) box.current.style.transform = ""; };
  return (
    <Reveal delay={delay} className="h-full">
      <div ref={box} onPointerMove={still ? undefined : lean} onPointerLeave={rest}
        className={`h-full transition-transform duration-200 ease-out will-change-transform ${className}`}>
        {children}
      </div>
    </Reveal>
  );
}

/** A thin bar across the top showing how far down the page you are. */
export function ScrollProgress() {
  const still = useReducedMotion();
  const { scrollYProgress } = useScroll();
  const scaleX = useSpring(scrollYProgress, { stiffness: 120, damping: 24, mass: 0.2 });
  if (still) return null;
  return <motion.div aria-hidden="true" style={{ scaleX }} className="fixed inset-x-0 top-0 z-50 h-0.5 origin-left bg-linear-to-r from-gold to-brand" />;
}

/** Moves slowly against the scroll so a backdrop feels deeper than the page. */
export function Parallax({ children, className = "", amount = 60 }: { children: ReactNode; className?: string; amount?: number }) {
  const still = useReducedMotion();
  const ref = useRef<HTMLDivElement>(null);
  const { scrollYProgress } = useScroll({ target: ref, offset: ["start end", "end start"] });
  const y = useTransform(scrollYProgress, [0, 1], [amount, -amount]);
  return <motion.div ref={ref} style={still ? undefined : { y }} className={className}>{children}</motion.div>;
}
