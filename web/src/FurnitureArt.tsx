import type { Kind } from "./types"

function Plant({ x, y, r }: { x: number; y: number; r: number }) {
  return (
    <g transform={"translate(" + x + " " + y + ")"}>
      <circle r={r * 0.8} cy={r * 0.1} fill="#543a2130" />
      <circle r={r * 0.74} fill="#fffdf5" stroke="#ad9377" strokeWidth={4} />
      <circle r={r * 0.54} fill="#635748" />
      {[0, 53, 102, 162, 210, 270, 321].map((a, i) => (
        <g key={a} transform={"rotate(" + a + ")"}>
          <ellipse
            cx="0"
            cy={-r * 0.48}
            rx={r * 0.29}
            ry={r * (i % 2 ? 0.63 : 0.54)}
            fill={["#5b9473", "#94bd7d", "#578d69", "#72a46f"][i % 4]}
          />
          <path d={"M0 0 V" + -r * 0.8} stroke="#d8e6ab" strokeWidth={r * 0.036} />
        </g>
      ))}
      <circle r={r * 0.24} fill="#aad379" />
    </g>
  )
}

export function FurnitureArt({ kind, alternate = false }: { kind: Kind; alternate?: boolean }) {
  if (kind === "sofa")
    return (
      <>
        <rect
          x="1"
          y="3"
          width="2198"
          height="944"
          rx="120"
          fill="#847cb5"
          stroke="#665f93"
          strokeWidth="14"
        />
        <rect
          x="75"
          y="4"
          width="2050"
          height="770"
          rx="86"
          fill="#978fca"
          stroke="#6b6199"
          strokeWidth="10"
        />
        {[0, 1, 2].map((n) => (
          <g key={n} transform={"translate(" + (193 + n * 608) + " 0)"}>
            <rect
              x="0"
              y="14"
              width="594"
              height="705"
              rx="64"
              fill="url(#seat)"
              stroke="#8980b8"
              strokeWidth="9"
            />
            <path
              d="M37 118 Q42 47 108 49 H490"
              fill="none"
              stroke="#ece8ff"
              strokeOpacity=".64"
              strokeWidth="9"
              strokeLinecap="round"
            />
            <rect
              x="-7"
              y="693"
              width="609"
              height="195"
              rx="69"
              fill="#bcb6ed"
              stroke="#8079ae"
              strokeWidth="10"
            />
            <path d="M40 744 H562" stroke="#d9d4fa" strokeWidth="10" strokeLinecap="round" />
          </g>
        ))}
        {[6, 2009].map((x) => (
          <g key={x}>
            <rect
              x={x}
              y="14"
              width="184"
              height="909"
              rx="78"
              fill="url(#seat)"
              stroke="#766da4"
              strokeWidth="11"
            />
            <path
              d={"M" + (x + 45) + " 120 V766"}
              stroke="#e4dffc"
              strokeWidth="12"
              strokeLinecap="round"
            />
          </g>
        ))}
        {[0, 1].map((n) => (
          <g
            key={n}
            transform={"translate(" + (n ? 1780 : 401) + " 489) rotate(" + (n ? 18 : -20) + ")"}
          >
            <path
              d="M-174 -154 Q-15 -125 166 -154 Q132 15 163 156 Q0 130 -170 157 Q-135 0 -174 -154"
              fill="#544d7440"
              transform="translate(6 24)"
            />
            <path
              d="M-174 -154 Q-15 -125 166 -154 Q132 15 163 156 Q0 130 -170 157 Q-135 0 -174 -154"
              fill={n ? "#f5dfc2" : "#f5f2e8"}
              stroke={n ? "#cead8c" : "#c7c3bb"}
              strokeWidth="8"
            />
            <path
              d="M-143 -127 L-91 -84 M128 123 L90 83 M133 -125 L80 -84 M-143 134 L-99 94"
              fill="none"
              stroke="#bcaf984a"
              strokeWidth="12"
              strokeLinecap="round"
            />
          </g>
        ))}
      </>
    )
  if (kind === "desk")
    return (
      <>
        <rect
          x="6"
          y="8"
          width="1188"
          height="684"
          rx="38"
          fill="url(#wood)"
          stroke="#a27e5e"
          strokeWidth="13"
        />
        <path d="M42 41 H1148 M43 650 H1152" stroke="#f9e9cf" strokeWidth="12" opacity=".8" />
        <path
          d="M57 123 Q137 106 332 128 M807 560 Q1019 540 1155 556 M53 390 Q142 398 286 378"
          stroke="#c69e6e"
          strokeWidth="6"
          opacity=".44"
          fill="none"
        />
        <rect x="465" y="70" width="270" height="196" rx="33" fill="#af907050" />
        <rect
          x="465"
          y="56"
          width="270"
          height="196"
          rx="33"
          fill="#c6c7cd"
          stroke="#93969d"
          strokeWidth="8"
        />
        <rect x="574" y="113" width="52" height="95" rx="10" fill="#626675" />
        <rect x="292" y="120" width="616" height="88" rx="25" fill="#333745" />
        <rect x="310" y="189" width="580" height="13" rx="5" fill="#697182" />
        <rect x="358" y="379" width="437" height="159" rx="24" fill="#a7886f" opacity=".45" />
        <rect
          x="354"
          y="365"
          width="437"
          height="159"
          rx="19"
          fill="#f3f5f7"
          stroke="#b3a995"
          strokeWidth="6"
        />
        {[0, 1, 2, 3].map((y) => (
          <path
            key={y}
            d={"M377 " + (392 + 32 * y) + " H768"}
            stroke="#a6aeb9"
            strokeWidth="18"
            strokeDasharray="22 8"
            opacity=".72"
          />
        ))}
        <rect
          x="851"
          y="373"
          width="72"
          height="112"
          rx="35"
          fill="#f8f6f2"
          stroke="#b1a28e"
          strokeWidth="8"
        />
        <path d="M887 386 V414" stroke="#9c9b9b" strokeWidth="6" />
        {alternate ? (
          <>
            <Plant x={1023} y={179} r={116} />
            <g transform="translate(95 245) rotate(-7)">
              <rect width="175" height="240" rx="12" fill="#8d8ac9" />
              <rect x="12" y="12" width="153" height="214" rx="10" fill="#f6f6ed" />
              <path d="M43 52 H120 M43 83 H120 M43 114 H95" stroke="#b6bac1" strokeWidth="10" />
            </g>
          </>
        ) : (
          <>
            <Plant x={171} y={149} r={107} />
            <g transform="translate(1010 239) rotate(7)">
              <rect width="127" height="214" rx="8" fill="#9b896e" />
              <rect x="-10" y="-10" width="127" height="214" rx="8" fill="#7586a2" />
              <rect x="5" y="-3" width="7" height="200" fill="#afc0da" />
              <rect x="25" y="22" width="66" height="32" fill="#e5edf5" />
            </g>
          </>
        )}
      </>
    )
  if (kind === "bed")
    return (
      <>
        <rect
          x="10"
          y="10"
          width="1580"
          height="1980"
          rx="80"
          fill="#f6f5ee"
          stroke="#938578"
          strokeWidth="18"
        />
        <rect x="14" y="14" width="1572" height="120" rx="30" fill="#a7836d" />
        {[140, 844].map((x) => (
          <rect
            key={x}
            x={x}
            y="210"
            width="617"
            height="356"
            rx="65"
            fill="#faf7ff"
            stroke="#cec9df"
            strokeWidth="16"
          />
        ))}
        <rect x="22" y="647" width="1556" height="1322" rx="69" fill="#9bbdba" />
        <rect x="26" y="634" width="1548" height="205" rx="30" fill="#cbdbd7" />
        <path d="M250 1020 V1850 M1350 1130 V1830" stroke="#87aba4" strokeWidth="15" />
      </>
    )
  return (
    <>
      <rect
        x="8"
        y="8"
        width="984"
        height="684"
        rx="28"
        fill={kind === "other" ? "#afcace" : "url(#wood)"}
        stroke="#846f5c"
        strokeWidth="14"
      />
      {kind === "closet" && (
        <path d="M500 14 V680 M421 420 V554 M580 420 V554" stroke="#806757" strokeWidth="15" />
      )}
      {kind === "table" && <Plant x={513} y={348} r={133} />}
    </>
  )
}

export function Chair() {
  return (
    <g>
      <rect x="-227" y="53" width="454" height="410" rx="163" fill="#33404016" />
      <rect
        x="-215"
        y="16"
        width="430"
        height="413"
        rx="160"
        fill="#879ca0"
        stroke="#52666f"
        strokeWidth="9"
      />
      <rect
        x="-189"
        y="23"
        width="378"
        height="330"
        rx="142"
        fill="#abc2c4"
        stroke="#758f96"
        strokeWidth="6"
      />
      <path
        d="M-199 251 Q-192 445 0 442 Q192 445 199 251"
        fill="none"
        stroke="#53696f"
        strokeWidth="68"
        strokeLinecap="round"
      />
      <path
        d="M-199 241 Q-192 417 0 416 Q192 417 199 241"
        fill="none"
        stroke="#8ba6ae"
        strokeWidth="46"
        strokeLinecap="round"
      />
      <path
        d="M-243 110 V283 M243 110 V283"
        fill="none"
        stroke="#586974"
        strokeWidth="36"
        strokeLinecap="round"
      />
    </g>
  )
}

export const artSize: Record<Kind, string> = {
  desk: "0 0 1200 700",
  sofa: "0 0 2200 950",
  bed: "0 0 1600 2000",
  closet: "0 0 1000 700",
  table: "0 0 1000 700",
  other: "0 0 1000 700",
}

export function Palette() {
  return (
    <svg width="0" height="0" style={{ position: "absolute" }} aria-hidden="true">
      <defs>
        <linearGradient id="wood" x1="0%" y1="0%" x2="95%" y2="100%">
          <stop stopColor="#f5dcba" />
          <stop offset="1" stopColor="#dfb588" />
        </linearGradient>
        <linearGradient id="seat" x1="0%" y1="0%" x2="40%" y2="100%">
          <stop stopColor="#e0ddff" />
          <stop offset=".44" stopColor="#c6c0ef" />
          <stop offset="1" stopColor="#aba5dd" />
        </linearGradient>
        <pattern id="floor" width="930" height="390" patternUnits="userSpaceOnUse">
          <rect width="930" height="390" fill="#fffaf2" />
          <path
            d="M0 0H930M0 130H930M0 260H930M180 0V130M540 130V260M840 260V390"
            stroke="#ebdfcc"
            strokeWidth="6"
            opacity=".52"
          />
          <path
            d="M74 206 Q193 187 376 199 M300 328 Q534 340 805 318 M242 77 L690 66"
            stroke="#f3e8d8"
            strokeWidth="5"
            fill="none"
          />
        </pattern>
        <pattern
          id="stripe"
          width="56"
          height="56"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="56" height="56" fill="#efedff" fillOpacity=".70" />
          <path d="M0 0V56" stroke="#a6a0db" strokeOpacity=".42" strokeWidth="12" />
        </pattern>
        <filter id="drop" x="-35%" y="-30%" width="180%" height="190%">
          <feDropShadow dx="10" dy="30" stdDeviation="30" floodColor="#322b22" floodOpacity=".23" />
        </filter>
      </defs>
    </svg>
  )
}

export function FurnitureIcon({ kind }: { kind: Kind }) {
  return (
    <svg viewBox="0 0 76 60" aria-hidden="true" className="furniture-icon">
      <ellipse cx="38" cy="48" rx="32" ry="6" fill="#26223a" opacity=".065" />
      {kind === "sofa" ? (
        <g strokeLinejoin="round" strokeWidth="1.1" stroke="#776eaf">
          <path d="M10 24 L16 14 L61 14 L66 24 V42 H10Z" fill="#9992d6" />
          {[0, 1].map((i) => (
            <rect key={i} x={14 + 24 * i} y="11" width="24" height="21" rx="5" fill="url(#seat)" />
          ))}
          <rect x="8" y="34" width="61" height="12" rx="4" fill="#958ccc" />
          <path d="M13 46V50H18V46M57 46V50H62V46" fill="#675842" stroke="#675842" />
          {[0, 1].map((i) => (
            <path
              key={i}
              transform={"translate(" + i * 24 + " 0)"}
              d="M16 28H37L39 35V39H14V35Z"
              fill="#d0cbf7"
            />
          ))}
          {[4, 60].map((x) => (
            <rect key={x} x={x} y="24" width="12" height="20" rx="5" fill="#b5abe7" />
          ))}
        </g>
      ) : kind === "desk" ? (
        <g strokeLinejoin="round">
          <path
            d="M12 30 V49 M61 30 V49 M21 27 V43 M54 27 V43"
            fill="none"
            stroke="#5d606c"
            strokeWidth="3"
            strokeLinecap="round"
          />
          <rect x="43" y="30" width="18" height="12" rx="1" fill="#d2a67b" />
          <path d="M49 35H55" stroke="#947859" strokeWidth="1.5" />
          <path d="M6 28L15 21H61L70 28V32H6Z" fill="#d1a377" stroke="#b68e64" />
          <path d="M6 28L15 21H61L70 28Z" fill="#f1d2aa" />
          <path d="M34 14V25 M29 25H39" stroke="#696574" strokeWidth="2" />
          <rect x="21" y="5" width="26" height="16" rx="2" fill="#444959" />
          <rect x="23" y="7" width="22" height="12" rx="1" fill="#9faebe" />
          <rect x="52" y="18" width="7" height="7" rx="2" fill="#fbf8e9" />
          <ellipse cx="54" cy="15" rx="2.7" ry="5" fill="#72a185" transform="rotate(-27 54 15)" />
          <ellipse cx="58" cy="16" rx="2.2" ry="4" fill="#659576" transform="rotate(31 58 16)" />
        </g>
      ) : (
        <svg x="8" y="7" width="60" height="44" viewBox={artSize[kind]}>
          <FurnitureArt kind={kind} />
        </svg>
      )}
    </svg>
  )
}
