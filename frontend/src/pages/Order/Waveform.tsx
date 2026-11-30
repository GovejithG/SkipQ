import { useEffect, useRef } from "react";

export default function Waveform({ analyser }: { analyser: AnalyserNode | null }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const drawing = canvas.current?.getContext("2d");
    if (!analyser || !drawing) return;
    const samples = new Uint8Array(analyser.fftSize);
    let animation = 0;
    const draw = () => {
      analyser.getByteTimeDomainData(samples);
      drawing.clearRect(0, 0, 120, 120);
      drawing.beginPath();
      drawing.strokeStyle = "#fff0d9";
      drawing.lineWidth = 2;
      for (let index = 0; index <= 96; index++) {
        const angle = Math.PI * 2 * index / 96;
        const sample = samples[Math.floor(index % 96 * samples.length / 96)];
        const radius = 43 + (sample - 128) / 128 * 13;
        const x = 60 + Math.cos(angle) * radius;
        const y = 60 + Math.sin(angle) * radius;
        if (!index) drawing.moveTo(x, y);
        else drawing.lineTo(x, y);
      }
      drawing.stroke();
      animation = requestAnimationFrame(draw);
    };
    draw();
    return () => cancelAnimationFrame(animation);
  }, [analyser]);
  return analyser ? <canvas ref={canvas} width={120} height={120} className="mic-wave" aria-hidden="true" /> : null;
}
