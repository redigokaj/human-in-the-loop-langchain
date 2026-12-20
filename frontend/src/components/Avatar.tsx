/** Mila, Brightwave Home's AI assistant: an original illustrated character. */
export function MilaAvatar({ size = 40, ring = false }: { size?: number; ring?: boolean }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 120 120"
      role="img"
      aria-label="Mila, AI assistant"
      className={ring ? 'rounded-full ring-4 ring-white shadow-md' : 'rounded-full'}
    >
      <defs>
        <linearGradient id="mila-bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#14b8a6" />
          <stop offset="1" stopColor="#0f766e" />
        </linearGradient>
        <clipPath id="mila-clip">
          <circle cx="60" cy="60" r="60" />
        </clipPath>
      </defs>
      <g clipPath="url(#mila-clip)">
        <rect width="120" height="120" fill="url(#mila-bg)" />
        {/* sun rays: the Brightwave mark */}
        <path d="M18 98a42 42 0 0 1 84 0" fill="none" stroke="#fbbf24" strokeOpacity=".35" strokeWidth="6" />
        {/* shoulders / sweater */}
        <path d="M22 120c2-22 18-32 38-32s36 10 38 32z" fill="#fde68a" />
        <path d="M48 90c4 6 20 6 24 0l-4-6H52z" fill="#f5c9a5" />
        {/* hair back */}
        <path d="M30 58c0-24 13-38 30-38s30 14 30 38c0 14-3 24-6 30H36c-3-6-6-16-6-30z" fill="#3f2a1f" />
        {/* neck */}
        <rect x="52" y="70" width="16" height="16" rx="6" fill="#e8b48e" />
        {/* face */}
        <ellipse cx="60" cy="56" rx="21" ry="24" fill="#f5c9a5" />
        {/* fringe */}
        <path d="M38 52c2-17 12-25 24-25 10 0 18 6 21 18-9-2-19-7-25-13-3 9-10 16-20 20z" fill="#3f2a1f" />
        {/* eyes */}
        <ellipse cx="51.5" cy="58" rx="2.6" ry="3.2" fill="#2b1d16" />
        <ellipse cx="68.5" cy="58" rx="2.6" ry="3.2" fill="#2b1d16" />
        <circle cx="52.4" cy="56.9" r=".9" fill="#fff" />
        <circle cx="69.4" cy="56.9" r=".9" fill="#fff" />
        {/* brows */}
        <path d="M47 52.5q4.5-3 9 0M64 52.5q4.5-3 9 0" stroke="#3f2a1f" strokeWidth="1.8" fill="none" strokeLinecap="round" />
        {/* cheeks + smile */}
        <circle cx="46" cy="66" r="3.5" fill="#f19c8c" opacity=".45" />
        <circle cx="74" cy="66" r="3.5" fill="#f19c8c" opacity=".45" />
        <path d="M53 67q7 6 14 0" stroke="#b4534a" strokeWidth="2.2" fill="none" strokeLinecap="round" />
        {/* headset */}
        <path d="M36 56a24 26 0 0 1 48 0" fill="none" stroke="#1c1917" strokeWidth="3.5" strokeLinecap="round" />
        <rect x="31" y="52" width="9" height="14" rx="4" fill="#fbbf24" />
        <rect x="80" y="52" width="9" height="14" rx="4" fill="#fbbf24" />
        <path d="M35 65q2 12 15 12" fill="none" stroke="#1c1917" strokeWidth="2.2" strokeLinecap="round" />
        <circle cx="51" cy="77" r="2.6" fill="#1c1917" />
      </g>
    </svg>
  )
}

export function ReviewerAvatar({ name, size = 28 }: { name: string; size?: number }) {
  const initials = name.split(' ').map((p) => p[0]).join('').slice(0, 2)
  const palette = ['bg-amber-500', 'bg-sky-600', 'bg-violet-600', 'bg-rose-500']
  const color = palette[name.length % palette.length]
  return (
    <span
      className={`${color} inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-white`}
      style={{ width: size, height: size, fontSize: size * 0.4 }}
    >
      {initials}
    </span>
  )
}
