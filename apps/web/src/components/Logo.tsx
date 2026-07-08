"use client";

interface LogoProps {
  size?: number;
  className?: string;
}

export default function Logo({ size = 36, className = "" }: LogoProps) {
  return (
    <div
      className={`relative flex items-center justify-center ${className}`}
      style={{ width: size, height: size }}
    >
      <svg viewBox="0 0 40 40" className="h-full w-full" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <linearGradient id="logo-grad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#6366f1" />
            <stop offset="100%" stopColor="#8b5cf6" />
          </linearGradient>
          <linearGradient id="logo-glow" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#818cf8" stopOpacity="0.3" />
            <stop offset="100%" stopColor="#a78bfa" stopOpacity="0.1" />
          </linearGradient>
        </defs>

        {/* Background glow */}
        <rect x="4" y="4" width="32" height="32" rx="10" fill="url(#logo-glow)" />

        {/* Main shape - stylized D */}
        <path
          d="M12 8 L24 8 C30 8 33 12 33 18 C33 24 30 28 24 28 L12 28 Z"
          fill="url(#logo-grad)"
          opacity="0.9"
        />

        {/* Inner cutout */}
        <path
          d="M16 12 L23 12 C27 12 29 14.5 29 18.5 C29 22.5 27 25 23 25 L16 25 Z"
          fill="white"
        />

        {/* Accent dot */}
        <circle cx="30" cy="32" r="3" fill="url(#logo-grad)" opacity="0.6" />

        {/* Small accent line */}
        <rect x="8" y="32" width="8" height="2" rx="1" fill="url(#logo-grad)" opacity="0.3" />
      </svg>
    </div>
  );
}
