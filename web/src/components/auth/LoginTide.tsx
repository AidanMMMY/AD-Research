import { useEffect, useRef } from 'react';

// Keep the animation clock out of React's render loop and out of the form.
export default function LoginTide() {
  const surface = useRef<HTMLCanvasElement>(null);
  const elapsed = useRef(0);
  useEffect(() => {
    const canvas = surface.current;
    if (!canvas || !window.requestAnimationFrame || !window.CanvasRenderingContext2D) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const spread = canvas.parentElement?.querySelector('.login-spread');
    if (!spread) return;
    const sections = Array.from(spread.querySelectorAll('.alloy-orbit ellipse'),
      el => ({el, original:el.getAttribute('transform')!}));
    let width = 0, height = 0, frame = 0, last = 0;
    let left = 0, right = 0, top = 0, bottom = 0;
    function render(t:number) {
      if (!ctx) return;
      ctx.clearRect(0, 0, width, height);
      // A standing wave crossed by a lower-frequency travelling wave.
      const rows = width < 840 ? 16 : 32;
      const step = Math.max(8, width / 200);
      const amplitude = Math.min(height * 0.24, 225);
      for (let i = 0; i < rows; i++) {
        const k = i / (rows - 1);
        ctx.fillStyle = i < rows * .62 ? '#437eff' : '#00aca8';
        ctx.globalAlpha = .12 + .42 * Math.sin(k * Math.PI);
        ctx.beginPath();
        for (let x = 0; x <= width; x += step) {
          const s = x / width;
          const a = Math.sin(6.5*s + .32*t + k*2);
          const b = Math.sin(11*s - .22*t + k*1.6);
          const y = height * (.51 + .24*(s-.5)) + amplitude * (a + .35*b + (k-.5)*1.65);
          if (x > left && x < right && y > top && y < bottom) continue;
          const radius = .7 + .54*(1 + Math.sin(14*s+.5*t+k*5))*.5;
          ctx.moveTo(x + radius, y);
          ctx.arc(x, y, radius, 0, Math.PI*2);
        }
        ctx.fill();
      }
      sections.forEach(({el,original}, i) => {
        const angle = 14*Math.sin(t*.52 - i*Math.PI/27) + 6*Math.sin(t*.29);
        el.setAttribute('transform', motion.matches ? original : original + ' rotate(' + angle + ')');
      });
    }
    function tick(now:number) {
      if (now - last >= 1000/24) {
        elapsed.current += Math.min(80, now-last)/1000;
        render(elapsed.current);
        last = now;
      }
      frame = requestAnimationFrame(tick);
    }
    function sync() {
      if (!canvas || !ctx || !spread) return;
      cancelAnimationFrame(frame);
      if (document.hidden) return;
      const bounds = spread.getBoundingClientRect();
      const surfaceBounds = canvas.getBoundingClientRect();
      left = bounds.left - surfaceBounds.left + 24;
      right = bounds.right - surfaceBounds.left - 24;
      top = bounds.top - surfaceBounds.top + 24;
      bottom = bounds.bottom - surfaceBounds.top - 24;
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      const dpr = Math.min(1.5, devicePixelRatio || 1, 2400/Math.max(width,height,1));
      canvas.width = Math.round(width*dpr);
      canvas.height = Math.round(height*dpr);
      ctx.setTransform(dpr,0,0,dpr,0,0);
      render(motion.matches ? 0 : elapsed.current);
      last = performance.now();
      if (!motion.matches) frame = requestAnimationFrame(tick);
    }
    sync();
    const observer = new ResizeObserver(sync);
    observer.observe(canvas);
    observer.observe(spread);
    motion.addEventListener('change', sync);
    document.addEventListener('visibilitychange', sync);
    return () => {
      observer.disconnect();
      motion.removeEventListener('change', sync);
      document.removeEventListener('visibilitychange', sync);
      cancelAnimationFrame(frame);
      sections.forEach(({el,original}) => el.setAttribute('transform',original));
    };
  }, []);
  return <canvas className="login-tide" ref={surface} aria-hidden="true" />;
}
