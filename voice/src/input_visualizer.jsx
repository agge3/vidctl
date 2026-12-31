import { useEffect, useRef } from 'react';

// Each bar is about 190 Hz wide, so 32 bars cover speech (0-6 kHz).
const BARS = 32;

export function InputVisualizer({ handleRef, volumeRef, muted }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const pen = canvas.getContext('2d');
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 256;
    const levels = new Uint8Array(BARS);
    const width = canvas.width / BARS;
    let track = null;
    let source = null;
    let frame = null;

    // Some browsers keep audio processing paused until the first click.
    const resume = () => context.resume();
    document.addEventListener('pointerdown', resume);

    const draw = () => {
      // The track changes when you pick another mic.
      const pc = handleRef.current?.webrtcStuff?.pc;
      const current = pc?.getSenders()[0]?.track;
      if (current && current !== track) {
        source?.disconnect();
        track = current;
        source = context.createMediaStreamSource(new MediaStream([track]));
        source.connect(analyser);
      }

      analyser.getByteFrequencyData(levels);
      pen.clearRect(0, 0, canvas.width, canvas.height);
      pen.fillStyle = '#90caf9';
      levels.forEach((level, i) => {
        // Janus applies the mic volume later, so match it here.
        const volume = volumeRef.current / 100;
        const height = (level / 255) * volume * canvas.height;
        pen.fillRect(i * width, canvas.height - height, width - 2, height);
      });
      frame = requestAnimationFrame(draw);
    };

    draw();

    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener('pointerdown', resume);
      context.close();
    };
  }, [handleRef, volumeRef]);

  return (
    <canvas
      ref={canvasRef}
      className={muted ? 'visualizer muted' : 'visualizer'}
      width="512"
      height="160"
    />
  );
}
