/** A twisted ring of elliptical sections. Decorative, independent of market values. */
export default function AlloyOrbit() {
  return (
    <svg className="alloy-orbit" viewBox="-180 -160 360 320" fill="none"
      stroke="currentColor" strokeWidth="1.1" aria-hidden="true">
      <g transform="rotate(-30)">
        {Array.from({ length: 108 }, (_, i) => {
          const angle = i * Math.PI / 54;
          const x = 104 * Math.cos(angle);
          const y = 62 * Math.sin(angle);
          return <ellipse key={i} rx="59" ry="28"
            transform={`translate(${x} ${y}) rotate(${i * 5 + 25})`} />;
        })}
      </g>
    </svg>
  );
}
