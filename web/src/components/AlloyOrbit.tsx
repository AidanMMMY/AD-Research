import { useEffect, useRef } from 'react';
import './AlloyOrbit.css';

// The original geometry stays fixed, including during clock and data refreshes.
const bands = Array.from({ length: 6 }, (_, band) => (
  <g key={band}>
    {Array.from({ length: 18 }, (_, j) => {
      const i = band * 18 + j;
      const angle = i * Math.PI / 54;
      const x = 104 * Math.cos(angle);
      const y = 62 * Math.sin(angle);
      return <ellipse key={i} rx="59" ry="28"
        transform={`translate(${x} ${y}) rotate(${i * 5 + 25})`} />;
    })}
  </g>
));

export default function AlloyOrbit({entrance}: {entrance?: 'cover' | 'auth'}) {
  const ref = useRef<SVGSVGElement>(null);
  useEffect(() => {
    const svg = ref.current;
    if (!svg || !entrance || !window.IntersectionObserver) return;
    let visible = false;
    const sync = () => svg.toggleAttribute('data-in-view',visible && !document.hidden);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      sync();
    });
    svg.toggleAttribute('data-observed', true);
    observer.observe(svg);
    document.addEventListener('visibilitychange',sync);
    return () => {
      observer.disconnect();
      svg.removeAttribute('data-observed');
      svg.removeAttribute('data-in-view');
      document.removeEventListener('visibilitychange',sync);
    };
  },[entrance]);

  return (
    <svg ref={ref} data-entrance={entrance} className="alloy-orbit" viewBox="-180 -160 360 320"
      fill="none" stroke="currentColor" strokeWidth="1.1" aria-hidden="true">
      <g transform="rotate(-30)">{bands}</g>
    </svg>
  );
}
