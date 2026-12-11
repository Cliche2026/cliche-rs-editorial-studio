import { useState } from "react";
// Illustrated newsroom avatars (drawn in SVG, not photos of real people).
export type AvatarSpec = { skin: string; hair: string; style: string; shirt: string; acc: string };

export function Avatar({ a, size = 64, className = "" }: { a: AvatarSpec; size?: number; className?: string }) {
  const s = a.skin, h = a.hair;
  let back = null, front = null, extra = null;
  switch (a.style) {
    case "bob":
      back = <path d="M22 46c0-18 10-28 28-28s28 10 28 28v22H22z" fill={h} />;
      front = <path d="M28 44c4-12 14-17 26-15 9 2 16 8 18 16-10-6-26-8-44-1z" fill={h} />; break;
    case "long":
      back = <path d="M20 48c0-20 12-30 30-30s30 10 30 30v40H20z" fill={h} />;
      front = <path d="M30 44c2-12 12-18 22-17 10 1 18 8 19 18-6-5-14-9-22-9-6 0-13 3-19 8z" fill={h} />; break;
    case "curly":
      back = <g fill={h}><circle cx="30" cy="34" r="12" /><circle cx="50" cy="24" r="14" /><circle cx="70" cy="34" r="12" />
        <circle cx="26" cy="52" r="11" /><circle cx="74" cy="52" r="11" /><circle cx="28" cy="68" r="9" /><circle cx="72" cy="68" r="9" /></g>;
      front = <path d="M32 42c6-10 30-12 36 0-12-4-24-4-36 0z" fill={h} />; break;
    case "bun":
      back = <><circle cx="50" cy="16" r="10" fill={h} /><path d="M27 46c0-15 10-24 23-24s23 9 23 24z" fill={h} /></>;
      front = <path d="M29 43c6-11 34-12 42 0-14-5-28-5-42 0z" fill={h} />; break;
    case "pony":
      back = <><path d="M70 34c14 6 14 30 6 44-2-14-6-24-12-30z" fill={h} /><path d="M27 46c0-15 10-24 23-24s23 9 23 24z" fill={h} /></>;
      front = <path d="M29 44c8-12 30-14 42-2-16-3-28-3-42 2z" fill={h} />; break;
    case "side":
      front = <path d="M29 42c0-13 9-19 21-19 13 0 21 7 21 17-8-6-22-8-42 2z" fill={h} />; break;
    case "beard":
      front = <path d="M29 40c1-11 10-16 21-16s20 5 21 16c-10-5-28-5-42 0z" fill={h} />;
      extra = <path d="M33 52c2 14 8 20 17 20s15-6 17-20c-3 6-8 8-17 8s-14-2-17-8z" fill={h} />; break;
    default:
      front = <path d="M29 41c1-12 10-17 21-17s20 5 21 17c-6-7-30-7-42 0z" fill={h} />;
  }
  return (
    <svg viewBox="0 0 100 100" width={size} height={size} className={`rounded-full block ${className}`} aria-hidden="true">
      <rect width="100" height="100" fill="#F3EEE6" />
      {back}
      <path d="M18 100c2-16 14-24 32-24s30 8 32 24z" fill={a.shirt} />
      <path d="M44 70h12v10c-4 3-8 3-12 0z" fill={s} />
      <ellipse cx="50" cy="50" rx="21" ry="24" fill={s} />
      <ellipse cx="29" cy="52" rx="3.5" ry="5" fill={s} /><ellipse cx="71" cy="52" rx="3.5" ry="5" fill={s} />
      {front}
      <circle cx="42" cy="50" r="2" fill="#2a211c" /><circle cx="58" cy="50" r="2" fill="#2a211c" />
      <path d="M44 61c3 3 9 3 12 0" stroke="#9a5d4a" strokeWidth="1.8" fill="none" strokeLinecap="round" />
      <circle cx="38" cy="58" r="3" fill="#E8907A" opacity=".25" /><circle cx="62" cy="58" r="3" fill="#E8907A" opacity=".25" />
      {extra}
      {a.acc === "glasses" && <g fill="none" stroke="#1d1a17" strokeWidth="1.6"><circle cx="42" cy="50" r="6" /><circle cx="58" cy="50" r="6" /><path d="M48 50h4" /></g>}
      {a.acc === "earrings" && <><circle cx="29" cy="58" r="2.2" fill="#C9A55A" /><circle cx="71" cy="58" r="2.2" fill="#C9A55A" /></>}
    </svg>
  );
}

// A person's face: the AI-generated portrait when it loads, the drawing otherwise.
export function Face({ p, size = 64, className = "" }: { p: { avatar: AvatarSpec; photo?: string; name: string }; size?: number; className?: string }) {
  const [broken, setBroken] = useState(false);
  if (!p.photo || broken) return <Avatar a={p.avatar} size={size} className={className} />;
  return <img src={p.photo} alt={p.name} width={size} height={size} loading="lazy" onError={() => setBroken(true)}
    className={`rounded-full object-cover block bg-[#F3EEE6] ${className}`} style={{ width: size, height: size }} />;
}
