// Copyright (C) 2026 Rohan Vitthal Kadam
// SPDX-License-Identifier: AGPL-3.0-only

interface FinPilotLogoProps {
  size?: number
  className?: string
}

/** Original FinPilot AI brand mark: navy squircle with emerald compass-chevron and white waypoint dot. */
export function FinPilotLogo({ size = 32, className = '' }: FinPilotLogoProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 32 32"
      width={size}
      height={size}
      className={className}
      role="img"
      aria-label="FinPilot AI"
    >
      <rect width="32" height="32" rx="8" fill="#0F172A" />
      <path d="M8 16L23 7.5L18 17.2L23.8 23.5Z" fill="#059669" />
      <circle cx="9.6" cy="22.4" r="2" fill="#FFFFFF" />
    </svg>
  )
}
